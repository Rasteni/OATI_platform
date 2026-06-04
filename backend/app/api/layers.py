"""
API пользовательских гео-слоёв.

POST   /api/layers/upload        — загрузить слой (GeoJSON или CSV с lat/lon)
GET    /api/layers               — список своих слоёв
GET    /api/layers/{id}          — получить слой с геоданными (для отрисовки)
PATCH  /api/layers/{id}          — переименовать / цвет / видимость
DELETE /api/layers/{id}          — удалить слой
GET    /api/layers/{id}/analysis — аналитика: какие нарушения внутри/снаружи + дашборд по слою

Все операции с owner-фильтром (изоляция кабинетов).
Анализ вхождения переиспользует point_in_polygon из services/geo.
"""
import json
import csv
import io
import re
from datetime import date
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, UploadFile, File, Form, Query
from pydantic import BaseModel
from sqlalchemy import select, func, and_
from sqlalchemy.orm import Session

from app.core.deps import require_user
from app.core.errors import APIError, ErrorCodes
from app.core.logging import get_logger
from app.database import get_db
from app.models import UserLayer, User, Violation
from app.services.geo import point_in_polygon

log = get_logger(__name__)

router = APIRouter(prefix="/api/layers", tags=["layers"])

_LAYER_COLORS = ["#4e9eff", "#2dba6e", "#f0843a", "#c020b0", "#e8c020", "#3ad0c0"]


def _extract_polygons(geojson: dict) -> list[list[list[float]]]:
    """Достаёт список колец-полигонов [[ [lon,lat], ... ], ...] из FeatureCollection.
    Поддерживает Polygon и MultiPolygon (берём внешние кольца)."""
    polys: list[list[list[float]]] = []
    feats = geojson.get("features", []) if geojson.get("type") == "FeatureCollection" else [geojson]
    for f in feats:
        geom = f.get("geometry") or f
        gt = geom.get("type")
        coords = geom.get("coordinates")
        if not coords:
            continue
        if gt == "Polygon":
            if coords:
                polys.append(coords[0])  # внешнее кольцо
        elif gt == "MultiPolygon":
            for poly in coords:
                if poly:
                    polys.append(poly[0])
    return polys


def _parse_mosru_geodata(raw: str) -> Optional[dict]:
    """Парсит геоданные формата data.mos.ru:
       {type=Polygon, coordinates=[[[lon, lat], ...]]}
    Это НЕ валидный JSON (ключи без кавычек, = вместо :). Чиним и парсим.
    Возвращает GeoJSON-геометрию или None."""
    if not raw or "coordinates" not in raw:
        return None
    s = raw.strip()
    try:
        # type=Polygon → "type":"Polygon"
        s = re.sub(r'type\s*=\s*(\w+)', r'"type":"\1"', s)
        # coordinates= → "coordinates":
        s = s.replace("coordinates=", '"coordinates":')
        # одинарные → двойные на всякий случай
        s = s.replace("'", '"')
        geom = json.loads(s)
        if geom.get("type") and geom.get("coordinates"):
            return {"type": geom["type"], "coordinates": geom["coordinates"]}
    except (json.JSONDecodeError, ValueError, TypeError):
        return None
    return None


def _csv_to_geojson(text: str) -> tuple[dict, int, str]:
    """CSV → GeoJSON. Поддерживает два формата:
       1) data.mos.ru — колонка Geodata/Геоданные с полигонами {type=Polygon,...}
       2) Простой CSV с колонками lat/lon (точки)
    Возвращает (geojson, count, geometry_type)."""
    sample = text[:2000]
    delim = ";" if sample.count(";") > sample.count(",") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delim)
    fields = reader.fieldnames or []
    headers = [h.strip().lower() for h in fields]

    # ── Формат 1: data.mos.ru с колонкой геоданных (полигоны) ──
    geo_keys = {"geodata", "геоданные", "geometry", "геометрия"}
    geo_col = next((fields[i] for i, h in enumerate(headers) if h in geo_keys), None)
    # колонка названия — для подписи
    name_keys = {"common name", "наименование", "name", "common_name", "название"}
    name_col = next((fields[i] for i, h in enumerate(headers) if h in name_keys), None)

    if geo_col:
        feats = []
        for row in reader:
            geom = _parse_mosru_geodata(str(row.get(geo_col, "")))
            if not geom:
                continue
            props = {k: v for k, v in row.items() if k != geo_col}
            if name_col and row.get(name_col):
                props["name"] = row[name_col]
            feats.append({"type": "Feature", "geometry": geom, "properties": props})
        if feats:
            gt = "point" if "Point" in feats[0]["geometry"]["type"] else "polygon"
            return {"type": "FeatureCollection", "features": feats}, len(feats), gt

    # ── Формат 2: lat/lon точки ──
    lat_keys = {"lat", "latitude", "широта", "y"}
    lon_keys = {"lon", "lng", "longitude", "долгота", "x"}
    lat_col = next((fields[i] for i, h in enumerate(headers) if h in lat_keys), None)
    lon_col = next((fields[i] for i, h in enumerate(headers) if h in lon_keys), None)
    if not lat_col or not lon_col:
        raise APIError(
            ErrorCodes.VALIDATION_FAILED,
            "В CSV не найдены ни колонка геоданных (Geodata/Геоданные), ни координаты (lat/lon).",
            status_code=400,
        )
    feats = []
    for row in reader:
        try:
            lat = float(str(row[lat_col]).replace(",", "."))
            lon = float(str(row[lon_col]).replace(",", "."))
        except (ValueError, TypeError, KeyError):
            continue
        props = {k: v for k, v in row.items() if k not in (lat_col, lon_col)}
        feats.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": props,
        })
    return {"type": "FeatureCollection", "features": feats}, len(feats), "point"


class LayerUpdate(BaseModel):
    name: Optional[str] = None
    color: Optional[str] = None
    is_visible: Optional[bool] = None


@router.post("/upload")
async def upload_layer(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_user)],
    file: UploadFile = File(...),
    name: str = Form(...),
    color: Optional[str] = Form(None),
):
    """Загрузка слоя из GeoJSON, CSV (lat/lon или data.mos.ru) или XLSX.
    Файл читается в память, парсится, сохраняется как FeatureCollection."""
    raw = await file.read()
    if len(raw) > 15 * 1024 * 1024:
        raise APIError(ErrorCodes.VALIDATION_FAILED, "Файл больше 15 МБ", status_code=400)

    fname = (file.filename or "").lower()
    geom_type = "polygon"

    # .numbers (Apple) — не поддерживаем, просим экспортировать
    if fname.endswith(".numbers"):
        raise APIError(
            ErrorCodes.VALIDATION_FAILED,
            "Формат Apple Numbers не поддерживается. В приложении Numbers: Файл → Экспорт → CSV (или Excel) и загрузите получившийся файл.",
            status_code=400,
        )

    # XLSX — конвертируем в CSV-текст через openpyxl, дальше как CSV
    if fname.endswith(".xlsx") or fname.endswith(".xls"):
        try:
            from openpyxl import load_workbook
            wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
            ws = wb.active
            rows_out = []
            for row in ws.iter_rows(values_only=True):
                cells = ["" if c is None else str(c) for c in row]
                # экранируем ; в значениях
                cells = [c.replace(";", ",") for c in cells]
                rows_out.append(";".join(cells))
            text = "\n".join(rows_out)
            geojson, count, geom_type = _csv_to_geojson(text)
        except APIError:
            raise
        except Exception:
            raise APIError(ErrorCodes.VALIDATION_FAILED, "Не удалось прочитать Excel-файл", status_code=400)
    else:
        # Текстовые форматы: GeoJSON или CSV
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1251", errors="replace")

        is_json = fname.endswith(".geojson") or fname.endswith(".json") or text.lstrip()[:1] in ("{", "[")
        if is_json and not fname.endswith(".csv"):
            try:
                geojson = json.loads(text)
            except json.JSONDecodeError:
                raise APIError(ErrorCodes.VALIDATION_FAILED, "Не удалось прочитать файл как GeoJSON", status_code=400)
            feats = geojson.get("features", []) if geojson.get("type") == "FeatureCollection" else [geojson]
            count = len(feats)
            if feats:
                gt = (feats[0].get("geometry") or {}).get("type", "")
                geom_type = "point" if "Point" in gt else "polygon"
        else:
            geojson, count, geom_type = _csv_to_geojson(text)

    if count == 0:
        raise APIError(ErrorCodes.VALIDATION_FAILED, "В файле не найдено объектов с координатами или геоданными", status_code=400)

    # Выбираем цвет: заданный или по счётчику слоёв
    existing = db.scalar(select(func.count(UserLayer.id)).where(UserLayer.owner_id == current_user.id)) or 0
    layer_color = color or _LAYER_COLORS[existing % len(_LAYER_COLORS)]

    layer = UserLayer(
        owner_id=current_user.id,
        name=name.strip()[:255] or "Слой без названия",
        geometry_type=geom_type,
        geojson_data=json.dumps(geojson, ensure_ascii=False),
        feature_count=count,
        color=layer_color,
        is_visible=True,
    )
    db.add(layer)
    db.commit()
    db.refresh(layer)
    log.info(f"Layer uploaded: id={layer.id} '{layer.name}' {geom_type} {count} features by user {current_user.id}")
    return {
        "id": layer.id, "name": layer.name, "geometry_type": layer.geometry_type,
        "feature_count": layer.feature_count, "color": layer.color, "is_visible": layer.is_visible,
    }


@router.get("")
def list_layers(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_user)],
):
    """Список слоёв пользователя (без геоданных — только метаданные для панели)."""
    rows = db.execute(
        select(UserLayer).where(UserLayer.owner_id == current_user.id).order_by(UserLayer.created_at.desc())
    ).scalars().all()
    return {
        "layers": [
            {
                "id": l.id, "name": l.name, "geometry_type": l.geometry_type,
                "feature_count": l.feature_count, "color": l.color,
                "is_visible": l.is_visible, "created_at": str(l.created_at),
            }
            for l in rows
        ]
    }


@router.get("/{layer_id}")
def get_layer(
    layer_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_user)],
):
    """Слой с геоданными — для отрисовки на карте."""
    layer = db.scalar(
        select(UserLayer).where(UserLayer.id == layer_id, UserLayer.owner_id == current_user.id)
    )
    if not layer:
        raise APIError(ErrorCodes.NOT_FOUND, "Слой не найден", status_code=404)
    return {
        "id": layer.id, "name": layer.name, "geometry_type": layer.geometry_type,
        "feature_count": layer.feature_count, "color": layer.color,
        "is_visible": layer.is_visible,
        "geojson": json.loads(layer.geojson_data),
    }


@router.patch("/{layer_id}")
def update_layer(
    layer_id: int,
    upd: LayerUpdate,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_user)],
):
    """Переименование / смена цвета / видимости слоя."""
    layer = db.scalar(
        select(UserLayer).where(UserLayer.id == layer_id, UserLayer.owner_id == current_user.id)
    )
    if not layer:
        raise APIError(ErrorCodes.NOT_FOUND, "Слой не найден", status_code=404)
    if upd.name is not None:
        layer.name = upd.name.strip()[:255] or layer.name
    if upd.color is not None:
        layer.color = upd.color
    if upd.is_visible is not None:
        layer.is_visible = upd.is_visible
    db.commit()
    return {"id": layer.id, "name": layer.name, "color": layer.color, "is_visible": layer.is_visible}


@router.delete("/{layer_id}")
def delete_layer(
    layer_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_user)],
):
    """Удалить слой."""
    layer = db.scalar(
        select(UserLayer).where(UserLayer.id == layer_id, UserLayer.owner_id == current_user.id)
    )
    if not layer:
        raise APIError(ErrorCodes.NOT_FOUND, "Слой не найден", status_code=404)
    db.delete(layer)
    db.commit()
    return {"deleted": True, "id": layer_id}


@router.get("/{layer_id}/analysis")
def analyze_layer(
    layer_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_user)],
):
    """
    Анализ вхождения нарушений в полигоны слоя.
    Возвращает:
      - inside_count / outside_count — сколько нарушений внутри/снаружи зон слоя
      - дашборд по слою: статусы, топ типов нарушений, доля устранения внутри зон
      - inside_ids — id нарушений внутри (для подсветки на карте)
    Работает только для слоёв-полигонов (для точек вхождение не считается).
    """
    layer = db.scalar(
        select(UserLayer).where(UserLayer.id == layer_id, UserLayer.owner_id == current_user.id)
    )
    if not layer:
        raise APIError(ErrorCodes.NOT_FOUND, "Слой не найден", status_code=404)

    if layer.geometry_type != "polygon":
        return {
            "layer_id": layer_id, "geometry_type": layer.geometry_type,
            "message": "Анализ вхождения доступен только для слоёв-полигонов",
            "inside_count": 0, "outside_count": 0,
        }

    geojson = json.loads(layer.geojson_data)
    polygons = _extract_polygons(geojson)
    if not polygons:
        return {"layer_id": layer_id, "inside_count": 0, "outside_count": 0,
                "message": "В слое нет полигонов"}

    # Берём все нарушения пользователя с координатами
    rows = db.execute(
        select(
            Violation.id, Violation.lat, Violation.lon,
            Violation.norm_status, Violation.violation_name_ekn,
        ).where(
            Violation.owner_id == current_user.id,
            Violation.lat.isnot(None), Violation.lon.isnot(None),
        )
    ).all()

    inside_ids = []
    inside_status: dict[str, int] = {}
    inside_types: dict[str, int] = {}
    inside_closed = 0
    for r in rows:
        hit = False
        for poly in polygons:
            if point_in_polygon(r.lon, r.lat, poly):
                hit = True
                break
        if hit:
            inside_ids.append(r.id)
            st = r.norm_status or "unknown"
            inside_status[st] = inside_status.get(st, 0) + 1
            if st == "closed":
                inside_closed += 1
            if r.violation_name_ekn:
                inside_types[r.violation_name_ekn] = inside_types.get(r.violation_name_ekn, 0) + 1

    inside_count = len(inside_ids)
    total_geo = len(rows)
    top_types = sorted(inside_types.items(), key=lambda x: -x[1])[:8]

    return {
        "layer_id": layer_id,
        "layer_name": layer.name,
        "geometry_type": "polygon",
        "polygon_count": len(polygons),
        "inside_count": inside_count,
        "outside_count": total_geo - inside_count,
        "total_with_coords": total_geo,
        "inside_close_rate": round(inside_closed / inside_count * 100, 1) if inside_count else 0,
        "inside_by_status": inside_status,
        "inside_top_types": [{"name": n, "count": c} for n, c in top_types],
        "inside_ids": inside_ids,
    }
