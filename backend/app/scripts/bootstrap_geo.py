"""
bootstrap_geo.py — единая точка входа для загрузки точных границ Москвы.

Скачивает admin_level=5 (округа) и admin_level=8 (районы) из OpenStreetMap
одним запросом к Overpass API, кеширует в файл, загружает в БД.

Запуск (однократно, нужен интернет):
    # Внутри Docker:
    docker compose exec app python -m app.scripts.bootstrap_geo

    # Локально:
    .venv/bin/python -m app.scripts.bootstrap_geo

    # Только скачать и сохранить кеш (без записи в БД):
    python -m app.scripts.bootstrap_geo --cache-only

    # Загрузить из уже скачанного кеша (без интернета):
    python -m app.scripts.bootstrap_geo --from-cache

Кеш сохраняется в: backend/app/data/moscow_geo_cache.json
"""

import argparse
import json
import logging
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("bootstrap_geo")

# ── Константы ─────────────────────────────────────────────────────────────────

CACHE_PATH = Path(__file__).resolve().parent.parent / "data" / "moscow_geo_cache.json"

OVERPASS_MIRRORS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
]

# Один запрос: и округа (admin_level=5), и районы (admin_level=8).
# Используем area-фильтр чтобы не зацепить районы за пределами Москвы.
OVERPASS_QUERY = """
[out:json][timeout:180];
// Находим Москву как область OSM
rel["name"="Москва"]["admin_level"="4"]->.moscow;
area.moscow->.msk;
(
  // Административные округа (уровень 5)
  relation["admin_level"="5"](area.msk);
  // Муниципальные районы (уровень 8)
  relation["admin_level"="8"](area.msk);
);
out geom qt;
"""

# Коды округов по русскому названию
DISTRICT_CODE_MAP = {
    "Центральный административный округ": "ЦАО",
    "Северный административный округ": "САО",
    "Северо-Восточный административный округ": "СВАО",
    "Восточный административный округ": "ВАО",
    "Юго-Восточный административный округ": "ЮВАО",
    "Южный административный округ": "ЮАО",
    "Юго-Западный административный округ": "ЮЗАО",
    "Западный административный округ": "ЗАО",
    "Северо-Западный административный округ": "СЗАО",
    "Зеленоградский административный округ": "ЗелАО",
    "Новомосковский административный округ": "НАО",
    "Троицкий административный округ": "ТАО",
    # OSM иногда даёт варианты написания
    "Центральный": "ЦАО",
    "Северный": "САО",
    "Северо-Восточный": "СВАО",
    "Восточный": "ВАО",
    "Юго-Восточный": "ЮВАО",
    "Южный": "ЮАО",
    "Юго-Западный": "ЮЗАО",
    "Западный": "ЗАО",
    "Северо-Западный": "СЗАО",
    "Зеленоградский": "ЗелАО",
    "Новомосковский": "НАО",
    "Троицкий": "ТАО",
}


# ── Geometry helpers ───────────────────────────────────────────────────────────

def assemble_rings(members: list[dict]) -> list[list[tuple[float, float]]]:
    """Собирает все внешние кольца из OSM way-членов relation."""
    outer_segs: list[list[tuple[float, float]]] = []
    for m in members:
        if m.get("type") != "way" or m.get("role") not in ("outer", ""):
            continue
        geom = m.get("geometry", [])
        if len(geom) < 2:
            continue
        outer_segs.append([(float(g["lon"]), float(g["lat"])) for g in geom])

    rings: list[list[tuple[float, float]]] = []
    while outer_segs:
        ring, outer_segs = _assemble_one_ring(outer_segs)
        if ring and len(ring) >= 4:
            rings.append(ring)
    return rings


def _assemble_one_ring(
    segments: list[list[tuple[float, float]]],
) -> tuple[list[tuple[float, float]] | None, list[list[tuple[float, float]]]]:
    if not segments:
        return None, []
    ring = list(segments[0])
    remaining = list(segments[1:])
    changed = True
    while changed and remaining:
        changed = False
        for i, seg in enumerate(remaining):
            if _close(seg[0], ring[-1]):
                ring.extend(seg[1:]); remaining.pop(i); changed = True; break
            if _close(seg[-1], ring[-1]):
                ring.extend(reversed(seg[:-1])); remaining.pop(i); changed = True; break
            if _close(seg[-1], ring[0]):
                ring = list(seg) + ring[1:]; remaining.pop(i); changed = True; break
            if _close(seg[0], ring[0]):
                ring = list(reversed(seg)) + ring[1:]; remaining.pop(i); changed = True; break
        if _close(ring[0], ring[-1]):
            break
    if not _close(ring[0], ring[-1]):
        ring.append(ring[0])
    return ring, remaining


def _close(a: tuple, b: tuple, eps: float = 1e-7) -> bool:
    return abs(a[0] - b[0]) < eps and abs(a[1] - b[1]) < eps


def largest_ring(rings: list[list[tuple]]) -> list[list[float]]:
    """Возвращает кольцо с наибольшей площадью (по числу точек — аппроксимация)."""
    if not rings:
        return []
    best = max(rings, key=lambda r: _ring_area(r))
    return [[lon, lat] for lon, lat in best]


def _ring_area(ring: list[tuple]) -> float:
    """Площадь Гаусса (знаковая) — для определения самого большого кольца."""
    n = len(ring)
    s = 0.0
    for i in range(n - 1):
        s += ring[i][0] * ring[i + 1][1] - ring[i + 1][0] * ring[i][1]
    return abs(s) / 2


def polygon_centroid(polygon: list[list[float]]) -> tuple[float, float]:
    n = len(polygon)
    if not n:
        return 0.0, 0.0
    lat = sum(p[1] for p in polygon) / n
    lon = sum(p[0] for p in polygon) / n
    return lat, lon


def simplify_rdp(points: list[list[float]], epsilon: float = 0.0002) -> list[list[float]]:
    """Ramer–Douglas–Peucker: упрощение линии. epsilon ~20м при масштабе Москвы."""
    if len(points) < 3:
        return points
    # Находим точку с максимальным отклонением
    start, end = points[0], points[-1]
    max_dist, max_idx = 0.0, 0
    for i in range(1, len(points) - 1):
        d = _point_line_dist(points[i], start, end)
        if d > max_dist:
            max_dist, max_idx = d, i
    if max_dist > epsilon:
        left = simplify_rdp(points[: max_idx + 1], epsilon)
        right = simplify_rdp(points[max_idx:], epsilon)
        return left[:-1] + right
    return [start, end]


def _point_line_dist(p, a, b) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    if dx == dy == 0:
        return ((p[0] - a[0]) ** 2 + (p[1] - a[1]) ** 2) ** 0.5
    t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy)
    t = max(0, min(1, t))
    nx, ny = a[0] + t * dx, a[1] + t * dy
    return ((p[0] - nx) ** 2 + (p[1] - ny) ** 2) ** 0.5


# ── Overpass fetch ─────────────────────────────────────────────────────────────

def fetch_overpass(query: str, timeout: int = 240) -> dict:
    data = urllib.parse.urlencode({"data": query}).encode()
    last_err = None
    for mirror in OVERPASS_MIRRORS:
        log.info("Запрос: %s (timeout %ds)", mirror, timeout)
        try:
            req = urllib.request.Request(
                mirror, data=data, method="POST",
                headers={"User-Agent": "oati-geo-bootstrap/1.0"},
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw)
        except Exception as e:
            log.warning("Ошибка зеркала %s: %s", mirror, e)
            last_err = e
            time.sleep(2)
    raise RuntimeError(f"Все зеркала Overpass недоступны. Последняя ошибка: {last_err}")


# ── Парсинг результата ─────────────────────────────────────────────────────────

def parse_elements(elements: list[dict]) -> tuple[list[dict], list[dict]]:
    """Разбирает элементы на округа (level=5) и районы (level=8)."""
    districts, raions = [], []

    for el in elements:
        if el.get("type") != "relation":
            continue
        tags = el.get("tags", {})
        level = tags.get("admin_level", "")
        name = tags.get("name", "").strip()
        if not name:
            continue

        rings = assemble_rings(el.get("members", []))
        if not rings:
            log.warning("  Нет геометрии: %s (level=%s)", name, level)
            continue

        polygon = largest_ring(rings)
        # Упрощаем — для округов чуть грубее, для районов точнее
        eps = 0.0003 if level == "5" else 0.00015
        polygon = simplify_rdp(polygon, eps)
        if len(polygon) < 4:
            continue

        lat, lon = polygon_centroid(polygon)

        if level == "5":
            code = DISTRICT_CODE_MAP.get(name) or DISTRICT_CODE_MAP.get(
                name.replace(" административный округ", "").strip()
            )
            if not code:
                log.warning("  Неизвестный округ: %s — пропускаю", name)
                continue
            short = name.replace(" административный округ", "").strip()
            districts.append({
                "code": code,
                "name": short,
                "full_name": name if "округ" in name else name + " административный округ",
                "lat": lat,
                "lon": lon,
                "polygon": polygon,
                "osm_id": str(el.get("id", "")),
            })
            log.info("  Округ: %s (%d точек)", code, len(polygon))

        elif level == "8":
            raions.append({
                "name": name,
                "lat": lat,
                "lon": lon,
                "polygon": polygon,
                "osm_id": str(el.get("id", "")),
            })

    return districts, raions


# ── Ray-casting привязка ───────────────────────────────────────────────────────

def point_in_polygon(lat: float, lon: float, polygon: list[list[float]]) -> bool:
    inside = False
    j = len(polygon) - 1
    for i in range(len(polygon)):
        xi, yi = polygon[i][0], polygon[i][1]
        xj, yj = polygon[j][0], polygon[j][1]
        if (yi > lat) != (yj > lat):
            if lon < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi:
                inside = not inside
        j = i
    return inside


def assign_district(lat: float, lon: float, districts: list[dict]) -> str | None:
    for d in districts:
        if point_in_polygon(lat, lon, d["polygon"]):
            return d["code"]
    # Fallback: ближайший по центроиду
    best, best_dist = None, float("inf")
    for d in districts:
        dist = (lat - d["lat"]) ** 2 + (lon - d["lon"]) ** 2
        if dist < best_dist:
            best_dist, best = dist, d["code"]
    return best


# ── Кеш ───────────────────────────────────────────────────────────────────────

def save_cache(districts: list[dict], raions: list[dict]):
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump({"districts": districts, "raions": raions}, f, ensure_ascii=False)
    log.info("Кеш сохранён: %s", CACHE_PATH)
    log.info("  Округов: %d", len(districts))
    log.info("  Районов: %d", len(raions))


def load_cache() -> tuple[list[dict], list[dict]]:
    if not CACHE_PATH.exists():
        raise FileNotFoundError(
            f"Кеш не найден: {CACHE_PATH}\n"
            "Запустите без --from-cache чтобы скачать данные."
        )
    with open(CACHE_PATH, encoding="utf-8") as f:
        data = json.load(f)
    log.info("Загружен кеш: %d округов, %d районов", len(data["districts"]), len(data["raions"]))
    return data["districts"], data["raions"]


# ── Запись в БД ────────────────────────────────────────────────────────────────

def write_to_db(districts: list[dict], raions: list[dict]):
    from app.database import SessionLocal
    from app.models import District, Raion, Violation

    db = SessionLocal()
    try:
        # 1. Округа
        log.info("Запись %d округов в БД...", len(districts))
        db.query(District).delete()
        db.commit()
        code_to_id: dict[str, int] = {}
        for d in districts:
            obj = District(
                code=d["code"],
                name=d["name"],
                full_name=d["full_name"],
                polygon_json=json.dumps(d["polygon"]),
            )
            db.add(obj)
            db.flush()
            code_to_id[d["code"]] = obj.id
        db.commit()
        log.info("  Округа записаны.")

        # 2. Районы
        log.info("Запись %d районов в БД...", len(raions))
        db.query(Raion).delete()
        db.commit()
        for i, r in enumerate(raions):
            district_code = assign_district(r["lat"], r["lon"], districts)
            district_id = code_to_id.get(district_code) if district_code else None
            obj = Raion(
                osm_id=r.get("osm_id", ""),
                name=r["name"],
                district_id=district_id,
                polygon_json=json.dumps(r["polygon"]),
            )
            db.add(obj)
            if i % 50 == 49:
                db.commit()
        db.commit()
        log.info("  Районы записаны.")

        # 3. Пересчёт привязки нарушений к округам
        log.info("Пересчёт привязки нарушений к округам и районам...")
        from app.services.geo import load_districts_cache, find_district_id
        cache = load_districts_cache(db)
        violations = db.query(Violation).all()
        v_updated = 0
        for v in violations:
            new_did = find_district_id(v.lat, v.lon, cache)
            if v.district_id != new_did:
                v.district_id = new_did
                v_updated += 1
        db.commit()
        log.info("  Обновлено привязок к округам: %d / %d", v_updated, len(violations))

        # 4. Пересчёт привязки к районам
        all_raion_objs = db.query(Raion).all()
        raion_cache = []
        for ro in all_raion_objs:
            try:
                raion_cache.append({
                    "id": ro.id,
                    "polygon": json.loads(ro.polygon_json),
                })
            except Exception:
                pass

        r_updated = 0
        for v in violations:
            new_rid = None
            for rc in raion_cache:
                if point_in_polygon(v.lat, v.lon, rc["polygon"]):
                    new_rid = rc["id"]
                    break
            if getattr(v, "raion_id", None) != new_rid:
                try:
                    v.raion_id = new_rid
                    r_updated += 1
                except Exception:
                    pass
        db.commit()
        log.info("  Обновлено привязок к районам: %d / %d", r_updated, len(violations))

        log.info("✓ Готово. БД обновлена.")
    except Exception as e:
        db.rollback()
        log.error("Ошибка записи в БД: %s", e)
        raise
    finally:
        db.close()


# ── Экспорт GeoJSON для фронтенда ─────────────────────────────────────────────

def export_geojson(districts: list[dict], raions: list[dict]):
    """Сохраняет два GeoJSON файла в static/geo/ для отдачи фронтенду без БД."""
    static_dir = Path(__file__).resolve().parent.parent.parent.parent / "frontend" / "geo"
    static_dir.mkdir(parents=True, exist_ok=True)

    # Округа
    dist_fc = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {
                    "id": d.get("code"),
                    "code": d["code"],
                    "name": d["name"],
                    "full_name": d["full_name"],
                },
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [d["polygon"]],
                },
            }
            for d in districts
        ],
    }
    with open(static_dir / "moscow_districts.geojson", "w", encoding="utf-8") as f:
        json.dump(dist_fc, f, ensure_ascii=False, separators=(",", ":"))
    log.info("GeoJSON округов: %s", static_dir / "moscow_districts.geojson")

    # Районы
    raion_fc = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {
                    "name": r["name"],
                    "district_code": assign_district(r["lat"], r["lon"], districts),
                    "osm_id": r.get("osm_id", ""),
                },
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [r["polygon"]],
                },
            }
            for r in raions
        ],
    }
    with open(static_dir / "moscow_raions.geojson", "w", encoding="utf-8") as f:
        json.dump(raion_fc, f, ensure_ascii=False, separators=(",", ":"))
    log.info("GeoJSON районов: %s", static_dir / "moscow_raions.geojson")


# ── Точка входа ───────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Загрузка геоданных Москвы из OSM")
    parser.add_argument("--cache-only", action="store_true",
                        help="Только скачать и сохранить кеш, не писать в БД")
    parser.add_argument("--from-cache", action="store_true",
                        help="Загрузить из уже скачанного кеша (без интернета)")
    parser.add_argument("--export-geojson", action="store_true",
                        help="Экспортировать GeoJSON в frontend/geo/")
    parser.add_argument("--no-db", action="store_true",
                        help="Не писать в БД (только кеш + GeoJSON)")
    args = parser.parse_args()

    if args.from_cache:
        districts, raions = load_cache()
    else:
        log.info("Запрашиваем данные из OpenStreetMap Overpass API...")
        log.info("Запрос займёт 1-3 минуты, это нормально.")
        raw = fetch_overpass(OVERPASS_QUERY)
        elements = raw.get("elements", [])
        log.info("Получено %d relations из OSM", len(elements))
        districts, raions = parse_elements(elements)

        # Привязываем районы к округам
        for r in raions:
            r["district_code"] = assign_district(r["lat"], r["lon"], districts)

        log.info("Разобрано: %d округов, %d районов", len(districts), len(raions))
        save_cache(districts, raions)

    if args.export_geojson or args.cache_only:
        export_geojson(districts, raions)

    if not args.cache_only and not args.no_db:
        write_to_db(districts, raions)
    else:
        log.info("БД не обновлялась (--cache-only или --no-db).")

    log.info("")
    log.info("═══════════════════════════════════════════════")
    log.info("  Округов в БД: %d / 12", len(districts))
    log.info("  Районов в БД: %d (ожидается ~125)", len(raions))
    log.info("═══════════════════════════════════════════════")


if __name__ == "__main__":
    main()
