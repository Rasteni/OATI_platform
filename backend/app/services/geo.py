"""
Геофункции для SQLite-версии. Заменяют функционал PostGIS:
- point_in_polygon — ray-casting алгоритм для ST_Within
- assign_districts — пересчёт привязки нарушений к округам
- assign_raions    — пересчёт привязки к районам
"""
import json
import logging
from typing import Iterable

from sqlalchemy.orm import Session

from app.models import District, Raion, Violation

log = logging.getLogger(__name__)


def point_in_polygon(lon: float, lat: float, polygon: list[list[float]]) -> bool:
    """Ray-casting. polygon — список [[lon, lat], ...]."""
    inside = False
    n = len(polygon)
    j = n - 1
    for i in range(n):
        xi, yi = polygon[i][0], polygon[i][1]
        xj, yj = polygon[j][0], polygon[j][1]
        if ((yi > lat) != (yj > lat)) and (lon < (xj - xi) * (lat - yi) / (yj - yi + 1e-12) + xi):
            inside = not inside
        j = i
    return inside


# ─── Округа ───

def find_district_id(lat: float, lon: float, districts_cache: list[tuple[int, list]]) -> int | None:
    """districts_cache — список (district_id, polygon)."""
    if lat is None or lon is None:
        return None
    for did, poly in districts_cache:
        if point_in_polygon(lon, lat, poly):
            return did
    return None


def load_districts_cache(db: Session) -> list[tuple[int, list]]:
    """Загружает [(id, polygon)] из БД для быстрых проверок."""
    rows = db.query(District.id, District.polygon_json).all()
    return [(r.id, json.loads(r.polygon_json)) for r in rows]


def assign_districts(db: Session, violation_ids: Iterable[int] | None = None, owner_id: int | None = None) -> int:
    """Пересчитывает district_id для нарушений с bbox-предфильтром.
    owner_id — ограничить пересчёт нарушениями конкретного владельца (изоляция)."""
    cache = load_districts_cache(db)
    if not cache:
        return 0

    # Предвычисляем bbox каждого округа
    fast_cache = []
    for did, poly in cache:
        lons = [p[0] for p in poly]
        lats = [p[1] for p in poly]
        fast_cache.append((did, poly, min(lons), min(lats), max(lons), max(lats)))

    q = db.query(Violation)
    if violation_ids is not None:
        q = q.filter(Violation.id.in_(list(violation_ids)))
    else:
        q = q.filter(Violation.district_id.is_(None))
    if owner_id is not None:
        q = q.filter(Violation.owner_id == owner_id)

    total = q.count()
    if total == 0:
        return 0

    log.info("[geo] Пересчёт округов для %d нарушений...", total)
    updated = 0

    for obj in q.yield_per(500):
        if obj.lat is None or obj.lon is None:
            continue
        for did, poly, min_lon, min_lat, max_lon, max_lat in fast_cache:
            if obj.lon < min_lon or obj.lon > max_lon or obj.lat < min_lat or obj.lat > max_lat:
                continue
            if point_in_polygon(obj.lon, obj.lat, poly):
                obj.district_id = did
                updated += 1
                break
    db.commit()
    return updated


# ─── Районы ───

def find_raion_id(
    lat: float, lon: float,
    raions_cache: list[tuple[int, int | None, list]],
    district_id: int | None = None,
) -> int | None:
    """
    raions_cache — список (raion_id, district_id, polygon).

    Если district_id передан — сначала ищем район внутри указанного округа
    (быстрее и точнее, потому что районы не перекрываются с чужими округами).
    Если не нашли в указанном округе — ищем во всех.
    """
    if lat is None or lon is None:
        return None

    # Сначала точечный поиск в нужном округе
    if district_id is not None:
        for rid, d_id, poly in raions_cache:
            if d_id == district_id and point_in_polygon(lon, lat, poly):
                return rid

    # Перебор всех если не нашли (или district_id неизвестен)
    for rid, _, poly in raions_cache:
        if point_in_polygon(lon, lat, poly):
            return rid

    return None


def load_raions_cache(db: Session) -> list[tuple[int, int | None, list]]:
    """Загружает [(id, district_id, polygon)] из БД."""
    rows = db.query(Raion.id, Raion.district_id, Raion.polygon_json).all()
    out = []
    for r in rows:
        try:
            poly = json.loads(r.polygon_json)
            out.append((r.id, r.district_id, poly))
        except Exception:
            continue
    return out


def assign_raions(db: Session, violation_ids: Iterable[int] | None = None, owner_id: int | None = None) -> int:
    """
    Пересчитывает raion_id для нарушений с известным lat/lon.
    Оптимизация: для каждого района считается bbox, и point-in-polygon
    вызывается только если точка попадает в bbox района. Это ускоряет
    в десятки раз для больших БД.
    owner_id — ограничить пересчёт нарушениями конкретного владельца (изоляция).
    """
    cache = load_raions_cache(db)
    if not cache:
        return 0

    # Предвычислим bbox для каждого района: (rid, district_id, polygon, min_lon, min_lat, max_lon, max_lat)
    fast_cache = []
    for rid, d_id, poly in cache:
        lons = [p[0] for p in poly]
        lats = [p[1] for p in poly]
        fast_cache.append((rid, d_id, poly, min(lons), min(lats), max(lons), max(lats)))

    q = db.query(Violation)
    if violation_ids is not None:
        q = q.filter(Violation.id.in_(list(violation_ids)))
    else:
        q = q.filter(Violation.raion_id.is_(None))
    if owner_id is not None:
        q = q.filter(Violation.owner_id == owner_id)

    total = q.count()
    if total == 0:
        return 0

    log.info("[geo] Пересчёт районов для %d нарушений...", total)
    updated = 0
    processed = 0
    last_log_pct = 0

    for obj in q.yield_per(500):  # streaming чтобы не загрузить всё в память
        processed += 1
        if obj.lat is None or obj.lon is None:
            continue
        lat, lon, did = obj.lat, obj.lon, obj.district_id

        # Сначала пробуем районы в том же округе (быстрее)
        if did is not None:
            for rid, d_id, poly, min_lon, min_lat, max_lon, max_lat in fast_cache:
                if d_id != did:
                    continue
                if lon < min_lon or lon > max_lon or lat < min_lat or lat > max_lat:
                    continue
                if point_in_polygon(lon, lat, poly):
                    obj.raion_id = rid
                    updated += 1
                    break
            else:
                # Не нашли в "своём" округе — ищем во всех
                for rid, d_id, poly, min_lon, min_lat, max_lon, max_lat in fast_cache:
                    if lon < min_lon or lon > max_lon or lat < min_lat or lat > max_lat:
                        continue
                    if point_in_polygon(lon, lat, poly):
                        obj.raion_id = rid
                        updated += 1
                        break
        else:
            for rid, _, poly, min_lon, min_lat, max_lon, max_lat in fast_cache:
                if lon < min_lon or lon > max_lon or lat < min_lat or lat > max_lat:
                    continue
                if point_in_polygon(lon, lat, poly):
                    obj.raion_id = rid
                    updated += 1
                    break

        # Лог прогресса каждые 10%
        pct = int(processed / total * 100)
        if pct >= last_log_pct + 10:
            log.info("[geo] Прогресс: %d%% (%d/%d, привязано %d)",
                     pct, processed, total, updated)
            last_log_pct = pct

    db.commit()
    return updated


def bbox_contains(lat: float, lon: float, bbox: tuple[float, float, float, float]) -> bool:
    """bbox = (min_lon, min_lat, max_lon, max_lat)"""
    min_lon, min_lat, max_lon, max_lat = bbox
    return min_lon <= lon <= max_lon and min_lat <= lat <= max_lat
