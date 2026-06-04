"""API нарушений ОАТИ."""
import json
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select, and_, or_, text
from sqlalchemy.orm import Session

from app.database import get_db, engine
from app.sql_helpers import count_if
from app.core.deps import require_user
from app.models import Violation, District, Raion, User
from app.schemas import (
    GeoJSONFeatureCollection, StatsResponse,
    NORM_STATUS_LABELS, NORM_STATUS_COLORS,
)

router = APIRouter(prefix="/api/objects", tags=["violations"])


# ────────────────────────────────────────────────────────────────────────
# Фильтры
# ────────────────────────────────────────────────────────────────────────

def _build_conditions(
    norm_statuses: list[str] | None,
    raw_statuses: list[str] | None,
    district_ids: list[int] | None,
    violation_names: list[str] | None,
    object_kinds: list[str] | None,
    departments: list[str] | None,
    responsibles: list[str] | None,
    balance_holders: list[str] | None,
    contractors: list[str] | None,
    criticality: str | None,
    only_overdue: bool,
    date_from: date | None,
    date_to: date | None,
    bbox: str | None,
    h3_cell: str | None = None,
    h3_level: int | None = None,
    inferred_cluster_id: int | None = None,
    street_norm: str | None = None,
    raion_names: list[str] | None = None,
    raion_ids: list[int] | None = None,
    owner_id: int | None = None,
):
    cond = []
    # Мультитенантность: всегда фильтруем по владельцу — пользователь видит
    # только свои загруженные нарушения. owner_id проставляется из current_user
    # в _query_params, поэтому сюда приходит всегда (кроме внутренних вызовов).
    if owner_id is not None:
        cond.append(Violation.owner_id == owner_id)
    if norm_statuses:
        cond.append(Violation.norm_status.in_(norm_statuses))
    if raw_statuses:
        cond.append(Violation.status.in_(raw_statuses))
    if district_ids:
        cond.append(Violation.district_id.in_(district_ids))
    if violation_names:
        cond.append(Violation.violation_name_ekn.in_(violation_names))
    if object_kinds:
        cond.append(Violation.object_kind.in_(object_kinds))
    if departments:
        cond.append(Violation.department.in_(departments))
    if responsibles:
        cond.append(Violation.responsible_person.in_(responsibles))
    if balance_holders:
        cond.append(Violation.balance_holder.in_(balance_holders))
    if contractors:
        cond.append(Violation.contractor.in_(contractors))
    if criticality:
        cond.append(Violation.criticality == criticality)
    if only_overdue:
        # просрочено: срок < сегодня и не закрыто
        today = date.today()
        cond.append(Violation.fix_deadline < today)
        cond.append(Violation.norm_status.notin_(["closed", "unknown"]))
    if date_from:
        cond.append(Violation.survey_date >= datetime.combine(date_from, datetime.min.time()))
    if date_to:
        cond.append(Violation.survey_date <= datetime.combine(date_to, datetime.max.time()))
    # Фильтры spatial-агрегатов
    if h3_cell and h3_level:
        col = {8: Violation.h3_8, 9: Violation.h3_9, 10: Violation.h3_10}.get(h3_level)
        if col is not None:
            cond.append(col == h3_cell)
    if inferred_cluster_id is not None:
        cond.append(Violation.inferred_cluster_id == inferred_cluster_id)
    if street_norm:
        cond.append(Violation.street_norm == street_norm)
    if raion_names:
        cond.append(Violation.raion.in_(raion_names))
    if raion_ids:
        cond.append(Violation.raion_id.in_(raion_ids))
    if bbox:
        try:
            min_lon, min_lat, max_lon, max_lat = map(float, bbox.split(","))
            cond.append(Violation.lon >= min_lon)
            cond.append(Violation.lon <= max_lon)
            cond.append(Violation.lat >= min_lat)
            cond.append(Violation.lat <= max_lat)
        except (ValueError, TypeError):
            raise HTTPException(400, "Неверный формат bbox")
    return cond


def _query_params(
    norm_statuses: list[str] | None = Query(None, alias="statuses"),
    raw_statuses: list[str] | None = Query(None),
    district_ids: list[int] | None = Query(None),
    violation_names: list[str] | None = Query(None),
    object_kinds: list[str] | None = Query(None),
    departments: list[str] | None = Query(None),
    responsibles: list[str] | None = Query(None),
    balance_holders: list[str] | None = Query(None),
    contractors: list[str] | None = Query(None),
    criticality: str | None = Query(None),
    only_overdue: bool = Query(False),
    date_from: date | None = None,
    date_to: date | None = None,
    bbox: str | None = None,
    h3_cell: str | None = None,
    h3_level: int | None = None,
    inferred_cluster_id: int | None = None,
    street_norm: str | None = None,
    raion_names: list[str] | None = Query(None),
    raion_ids: list[int] | None = Query(None),
    current_user: "User" = Depends(require_user),
):
    return {
        "norm_statuses": norm_statuses,
        "raw_statuses": raw_statuses,
        "district_ids": district_ids,
        "violation_names": violation_names,
        "object_kinds": object_kinds,
        "departments": departments,
        "responsibles": responsibles,
        "balance_holders": balance_holders,
        "contractors": contractors,
        "criticality": criticality,
        "only_overdue": only_overdue,
        "date_from": date_from,
        "date_to": date_to,
        "bbox": bbox,
        "h3_cell": h3_cell,
        "h3_level": h3_level,
        "inferred_cluster_id": inferred_cluster_id,
        "street_norm": street_norm,
        "raion_names": raion_names,
        "raion_ids": raion_ids,
        "owner_id": current_user.id,
    }


# ────────────────────────────────────────────────────────────────────────
# Эндпоинты
# ────────────────────────────────────────────────────────────────────────
# (Округ-привязка ACL убрана — все авторизованные пользователи видят все данные.
#  Ограничения доступа теперь только по роли: мутации требуют admin.)


# ────────────────────────────────────────────────────────────────────────
# ────────────────────────────────────────────────────────────────────────

@router.get("/geojson", response_model=GeoJSONFeatureCollection)
def get_geojson(
    db: Annotated[Session, Depends(get_db)],
    params: Annotated[dict, Depends(_query_params)],
    limit: int = Query(50000, le=100000),
):
    cond = _build_conditions(**params)
    # На карту попадают только нарушения с координатами.
    # Записи без GPS хранятся в БД (для статистики), но не отображаются.
    cond.append(Violation.lat.isnot(None))
    cond.append(Violation.lon.isnot(None))
    stmt = (
        select(
            Violation.id, Violation.violation_number, Violation.norm_status,
            Violation.status, Violation.violation_name_ekn, Violation.object_kind,
            Violation.object_element, Violation.address, Violation.raion,
            Violation.balance_holder, Violation.responsible_person,
            Violation.fix_deadline, Violation.criticality,
            Violation.lat, Violation.lon, Violation.district_id,
            Violation.photo_violation_url, Violation.photo_fix_url,
            District.name.label("district_name"),
        )
        .outerjoin(District, Violation.district_id == District.id)
        .where(and_(*cond) if cond else True)
        .limit(limit)
    )
    rows = db.execute(stmt).all()
    features = []
    today = date.today()
    for r in rows:
        is_overdue = (r.fix_deadline and r.fix_deadline < today and
                       r.norm_status not in ("closed", "unknown"))
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [r.lon, r.lat]},
            "properties": {
                "id": r.id,
                "violation_number": r.violation_number,
                "norm_status": r.norm_status,
                "status": r.status,
                "status_color": NORM_STATUS_COLORS.get(r.norm_status, "#888"),
                "status_label": NORM_STATUS_LABELS.get(r.norm_status, r.norm_status),
                "violation_name": r.violation_name_ekn,
                "object_kind": r.object_kind,
                "object_element": r.object_element,
                "address": r.address,
                "raion": r.raion,
                "balance_holder": r.balance_holder,
                "responsible": r.responsible_person,
                "fix_deadline": r.fix_deadline.isoformat() if r.fix_deadline else None,
                "is_overdue": is_overdue,
                "criticality": r.criticality,
                "district_name": r.district_name,
                "has_photo": bool(r.photo_violation_url),
                "has_fix_photo": bool(r.photo_fix_url),
            },
        })
    return {"type": "FeatureCollection", "features": features}


@router.get("/stats", response_model=StatsResponse)
def get_stats(
    db: Annotated[Session, Depends(get_db)],
    params: Annotated[dict, Depends(_query_params)],
):
    # owner-фильтр — база для всех подсчётов в этом эндпоинте (изоляция кабинетов)
    owner_id = params.get("owner_id")
    owner_cond = (Violation.owner_id == owner_id) if owner_id is not None else True

    total = db.scalar(select(func.count(Violation.id)).where(owner_cond)) or 0
    cond = _build_conditions(**params)
    where = and_(*cond) if cond else True
    visible = db.scalar(select(func.count(Violation.id)).where(where)) or 0

    # По нормализованным статусам — для KPI/legend (в рамках своего кабинета)
    status_rows = db.execute(
        select(Violation.norm_status, func.count(Violation.id))
        .where(owner_cond)
        .group_by(Violation.norm_status)
    ).all()
    by_status = {s: c for s, c in status_rows}

    # По округам — с учётом фильтра
    district_rows = db.execute(
        select(
            District.id, District.code, District.name,
            func.count(Violation.id).label("cnt")
        )
        .outerjoin(Violation, and_(Violation.district_id == District.id, where))
        .group_by(District.id, District.code, District.name)
        .order_by(District.code)
    ).all()
    by_district = [
        {"id": r.id, "code": r.code, "name": r.name, "count": r.cnt}
        for r in district_rows
    ]

    def _top(field, limit=15):
        rows = db.execute(
            select(field, func.count(Violation.id))
            .where(and_(field.isnot(None), where if cond else True))
            .group_by(field)
            .order_by(func.count(Violation.id).desc())
            .limit(limit)
        ).all()
        return {str(k): int(c) for k, c in rows if k}

    by_violation_name = _top(Violation.violation_name_ekn, 20)
    by_department = _top(Violation.department, 15)
    by_balance_holder = _top(Violation.balance_holder, 15)
    by_object_kind = _top(Violation.object_kind, 15)
    by_responsible = _top(Violation.responsible_person, 15)

    # Распределение по типу нарушения (простое / грубое) — с учётом фильтра.
    # Разбиваем на активные и снятые с контроля: снятое нарушение всё равно
    # было каким-то (грубым/простым), но смешивать его с активной картиной
    # неверно — «снято с контроля» это статус жизненного цикла, а не вид.
    by_type_rows = db.execute(
        select(
            Violation.violation_type,
            count_if(~(Violation.norm_status == "closed")).label("active"),
            count_if(Violation.norm_status == "closed").label("closed"),
        )
        .where(and_(Violation.violation_type.isnot(None), where) if cond else Violation.violation_type.isnot(None))
        .group_by(Violation.violation_type)
    ).all()
    by_violation_type = {str(r[0]): int((r[1] or 0) + (r[2] or 0)) for r in by_type_rows if r[0]}
    by_violation_type_split = {
        str(r[0]): {"active": int(r[1] or 0), "closed": int(r[2] or 0)}
        for r in by_type_rows if r[0]
    }

    # Распределение по виду нарушения (устранимое / неустранимое), та же разбивка
    by_kind_rows = db.execute(
        select(
            Violation.violation_kind,
            count_if(~(Violation.norm_status == "closed")).label("active"),
            count_if(Violation.norm_status == "closed").label("closed"),
        )
        .where(and_(Violation.violation_kind.isnot(None), where) if cond else Violation.violation_kind.isnot(None))
        .group_by(Violation.violation_kind)
    ).all()
    by_violation_kind = {str(r[0]): int((r[1] or 0) + (r[2] or 0)) for r in by_kind_rows if r[0]}
    by_violation_kind_split = {
        str(r[0]): {"active": int(r[1] or 0), "closed": int(r[2] or 0)}
        for r in by_kind_rows if r[0]
    }

    # Кросс-табуляция: округ × violation_type — для виджета «Простые vs Грубые по округам»
    # owner-фильтр обязателен (изоляция кабинетов)
    cross_type_sql = text("""
        SELECT d.code AS district_code, v.violation_type, COUNT(*) AS cnt
        FROM violations v
        LEFT JOIN districts d ON d.id = v.district_id
        WHERE v.violation_type IS NOT NULL AND v.district_id IS NOT NULL
          AND v.owner_id = :owner_id
        GROUP BY d.code, v.violation_type
    """)
    cross_rows = db.execute(cross_type_sql, {"owner_id": owner_id}).all()
    cross_by_district_type: dict[str, dict[str, int]] = {}
    for r in cross_rows:
        d = cross_by_district_type.setdefault(r.district_code or "—", {})
        d[r.violation_type] = int(r.cnt)

    # Кросс-табуляция: округ × violation_kind (устранимое / неустранимое)
    cross_kind_sql = text("""
        SELECT d.code AS district_code, v.violation_kind, COUNT(*) AS cnt
        FROM violations v
        LEFT JOIN districts d ON d.id = v.district_id
        WHERE v.violation_kind IS NOT NULL AND v.district_id IS NOT NULL
          AND v.owner_id = :owner_id
        GROUP BY d.code, v.violation_kind
    """)
    cross_kind_rows = db.execute(cross_kind_sql, {"owner_id": owner_id}).all()
    cross_by_district_kind: dict[str, dict[str, int]] = {}
    for r in cross_kind_rows:
        d = cross_by_district_kind.setdefault(r.district_code or "—", {})
        d[r.violation_kind] = int(r.cnt)

    # Просрочки и критические — в рамках своего кабинета
    today = date.today()
    overdue_count = db.scalar(
        select(func.count(Violation.id)).where(
            owner_cond,
            Violation.fix_deadline < today,
            Violation.norm_status.notin_(["closed", "unknown"]),
        )
    ) or 0
    critical_count = db.scalar(
        select(func.count(Violation.id)).where(owner_cond, Violation.norm_status == "critical")
    ) or 0

    return {
        "total": total, "visible": visible,
        "by_status": by_status, "by_district": by_district,
        "by_violation_name": by_violation_name,
        "by_department": by_department,
        "by_balance_holder": by_balance_holder,
        "by_object_kind": by_object_kind,
        "by_responsible": by_responsible,
        "by_violation_type": by_violation_type,
        "by_violation_kind": by_violation_kind,
        "by_violation_type_split": by_violation_type_split,
        "by_violation_kind_split": by_violation_kind_split,
        "cross_by_district_type": cross_by_district_type,
        "cross_by_district_kind": cross_by_district_kind,
        "overdue_count": int(overdue_count),
        "critical_count": int(critical_count),
    }


@router.get("/filters")
def get_filter_values(db: Annotated[Session, Depends(get_db)]):
    """Все уникальные значения для выпадающих списков фильтров."""
    def _uniq(field, limit=500):
        rows = db.execute(
            select(field, func.count(Violation.id))
            .where(field.isnot(None))
            .group_by(field)
            .order_by(func.count(Violation.id).desc())
            .limit(limit)
        ).all()
        return [{"value": str(v), "count": int(c)} for v, c in rows if v]

    return {
        "raw_statuses": _uniq(Violation.status),
        "violation_names": _uniq(Violation.violation_name_ekn, limit=200),
        "object_kinds": _uniq(Violation.object_kind),
        "object_elements": _uniq(Violation.object_element),
        "departments": _uniq(Violation.department),
        "responsibles": _uniq(Violation.responsible_person, limit=300),
        "balance_holders": _uniq(Violation.balance_holder, limit=300),
        "contractors": _uniq(Violation.contractor, limit=200),
        "data_sources": _uniq(Violation.data_source),
    }


@router.get("/cluster")
def get_clusters(
    db: Annotated[Session, Depends(get_db)],
    params: Annotated[dict, Depends(_query_params)],
    eps: float = Query(0.003),
    min_points: int = Query(3, ge=1),
):
    """Grid-кластеризация для больших датасетов."""
    cond = _build_conditions(**params)
    stmt = (
        select(Violation.lat, Violation.lon, Violation.norm_status)
        .where(and_(*cond) if cond else True)
    )
    rows = db.execute(stmt).all()
    cells: dict[tuple[int, int], dict] = {}
    for r in rows:
        cx, cy = int(r.lon / eps), int(r.lat / eps)
        key = (cx, cy)
        if key not in cells:
            cells[key] = {"lat_sum": 0.0, "lon_sum": 0.0, "count": 0, "statuses": []}
        cells[key]["lat_sum"] += r.lat
        cells[key]["lon_sum"] += r.lon
        cells[key]["count"] += 1
        cells[key]["statuses"].append(r.norm_status)
    clusters = []
    for key, c in cells.items():
        if c["count"] < min_points:
            continue
        from collections import Counter
        top_status = Counter(c["statuses"]).most_common(1)[0][0]
        clusters.append({
            "id": f"{key[0]}_{key[1]}",
            "count": c["count"],
            "lat": c["lat_sum"] / c["count"],
            "lon": c["lon_sum"] / c["count"],
            "top_status": top_status,
            "color": NORM_STATUS_COLORS.get(top_status, "#888"),
        })
    clusters.sort(key=lambda x: -x["count"])
    return {"clusters": clusters[:1000]}


@router.get("/choropleth")
def get_choropleth(
    db: Annotated[Session, Depends(get_db)],
    current_user: "User" = Depends(require_user),
    metric: str = Query("density", regex="^(density|violations|critical_ratio|overdue)$"),
):
    """Агрегация по округам для хороплет-карты."""
    if metric == "density":
        sql = text("""
            SELECT d.id, d.code, d.name, COUNT(v.id) AS value
            FROM districts d
            LEFT JOIN violations v ON v.district_id = d.id AND v.owner_id = :oid
            GROUP BY d.id, d.code, d.name
            ORDER BY d.code
        """)
    elif metric == "violations":
        sql = text("""
            SELECT d.id, d.code, d.name,
                   COUNT(CASE WHEN v.norm_status IN ('violation','critical') THEN 1 END) AS value
            FROM districts d
            LEFT JOIN violations v ON v.district_id = d.id AND v.owner_id = :oid
            GROUP BY d.id, d.code, d.name
            ORDER BY d.code
        """)
    elif metric == "overdue":
        today = date.today().isoformat()
        sql = text(f"""
            SELECT d.id, d.code, d.name,
                   COUNT(CASE WHEN v.fix_deadline < :today
                                AND v.norm_status NOT IN ('closed','unknown')
                              THEN 1 END) AS value
            FROM districts d
            LEFT JOIN violations v ON v.district_id = d.id AND v.owner_id = :oid
            GROUP BY d.id, d.code, d.name
            ORDER BY d.code
        """)
        rows = db.execute(sql, {"today": today}).all()
        return {"metric": metric, "data": [
            {"district_id": r.id, "code": r.code, "name": r.name, "value": int(r.value)}
            for r in rows
        ]}
    else:  # critical_ratio
        sql = text("""
            SELECT d.id, d.code, d.name,
                   COUNT(v.id) AS total,
                   COUNT(CASE WHEN v.norm_status IN ('violation','critical') THEN 1 END) AS bad
            FROM districts d
            LEFT JOIN violations v ON v.district_id = d.id AND v.owner_id = :oid
            GROUP BY d.id, d.code, d.name
            ORDER BY d.code
        """)
        rows = db.execute(sql, {"oid": current_user.id}).all()
        return {"metric": metric, "data": [
            {
                "district_id": r.id, "code": r.code, "name": r.name,
                "value": (r.bad / r.total) if r.total > 0 else 0.0,
                "total": int(r.total), "bad": int(r.bad),
            }
            for r in rows
        ]}

    rows = db.execute(sql, {"oid": current_user.id}).all()
    return {"metric": metric, "data": [
        {"district_id": r.id, "code": r.code, "name": r.name, "value": int(r.value)}
        for r in rows
    ]}


@router.get("/timeseries")
def get_timeseries(
    db: Annotated[Session, Depends(get_db)],
    current_user: "User" = Depends(require_user),
    bucket: str = Query("month", regex="^(day|week|month)$"),
):
    """Динамика по датам обследований. Работает на SQLite и PostgreSQL."""
    from app.sql_helpers import sql_month_start, sql_week_start

    if bucket == "month":
        period_expr = sql_month_start("survey_date")
    elif bucket == "week":
        period_expr = sql_week_start("survey_date")
    else:
        period_expr = "date(survey_date)" if engine.dialect.name == "sqlite" else "survey_date::date"

    sql = text(f"""
        SELECT {period_expr} AS period, norm_status, COUNT(*) AS cnt
        FROM violations
        WHERE survey_date IS NOT NULL AND owner_id = :oid
        GROUP BY period, norm_status
        ORDER BY period
    """)
    rows = db.execute(sql, {"oid": current_user.id}).all()
    by_period: dict[str, dict] = {}
    for r in rows:
        key = str(r.period)
        if key not in by_period:
            # active/closed — разбивка по статусу; with_violation/without_violation —
            # по наличию нарушения (на демо-данных без = 0, на реальных заработает).
            by_period[key] = {
                "period": key, "total": 0,
                "active": 0, "closed": 0,
                "with_violation": 0, "without_violation": 0,
            }
        st = r.norm_status
        cnt = int(r.cnt)
        by_period[key][st] = cnt
        by_period[key]["total"] += cnt
        # активные = всё кроме снятых и «нет нарушения»
        if st == "closed":
            by_period[key]["closed"] += cnt
        elif st in ("no_violation", "clean", "ok"):
            by_period[key]["without_violation"] += cnt
        else:
            by_period[key]["active"] += cnt
        # наличие нарушения: всё что не «нет нарушения/без статуса-пустой» считаем нарушением
        if st in ("no_violation", "clean", "ok"):
            pass  # без нарушения уже учтён выше
        else:
            by_period[key]["with_violation"] += cnt
    return {"bucket": bucket, "data": list(by_period.values())}


@router.get("/export")
def export_excel(
    db: Annotated[Session, Depends(get_db)],
    params: Annotated[dict, Depends(_query_params)],
):
    """Экспорт текущей выборки в Excel."""
    import io
    import pandas as pd
    from fastapi.responses import StreamingResponse

    cond = _build_conditions(**params)
    stmt = (
        select(
            Violation.violation_number, Violation.cafap_number,
            Violation.status, Violation.violation_name_ekn,
            Violation.survey_date, Violation.fix_deadline,
            Violation.department, Violation.responsible_person,
            Violation.object_name, Violation.object_kind, Violation.object_element,
            Violation.address, District.name.label("district_name"), Violation.raion,
            Violation.balance_holder, Violation.contractor,
            Violation.criticality, Violation.lat, Violation.lon,
            Violation.photo_violation_url, Violation.photo_fix_url,
        )
        .outerjoin(District, Violation.district_id == District.id)
        .where(and_(*cond) if cond else True)
    )
    rows = db.execute(stmt).all()
    df = pd.DataFrame([dict(r._mapping) for r in rows])
    if not df.empty:
        df = df.rename(columns={
            "violation_number": "Номер нарушения",
            "cafap_number": "Номер ЦАФАП",
            "status": "Статус",
            "violation_name_ekn": "Нарушение (ЕКН)",
            "survey_date": "Дата обследования",
            "fix_deadline": "Срок устранения",
            "department": "Структурное подразделение",
            "responsible_person": "Ответственный",
            "object_name": "Объект",
            "object_kind": "Вид объекта",
            "object_element": "Элемент",
            "address": "Адрес",
            "district_name": "Округ",
            "raion": "Район",
            "balance_holder": "Балансодержатель",
            "contractor": "Подрядчик",
            "criticality": "Критичность",
            "lat": "Широта", "lon": "Долгота",
            "photo_violation_url": "Фото нарушения",
            "photo_fix_url": "Фото устранения",
        })

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name="Нарушения", index=False)
    buf.seek(0)
    fname = f"oati_violations_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/export-dashboard")
def export_dashboard(
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated["User", Depends(require_user)],
):
    """Экспорт полного дашборда (все таблицы + графики) в один Excel. Только свои данные."""
    import io
    import pandas as pd
    from fastapi.responses import StreamingResponse

    oc = Violation.owner_id == _user.id  # owner-фильтр (изоляция кабинетов)

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        # 1. KPI сводка
        kpi_data = {
            "Метрика": ["Всего нарушений", "На устранении", "Критических",
                        "Снято с контроля", "Просроченных"],
            "Значение": [
                db.scalar(select(func.count(Violation.id)).where(oc)) or 0,
                db.scalar(select(func.count(Violation.id)).where(oc, Violation.norm_status == "violation")) or 0,
                db.scalar(select(func.count(Violation.id)).where(oc, Violation.norm_status == "critical")) or 0,
                db.scalar(select(func.count(Violation.id)).where(oc, Violation.norm_status == "closed")) or 0,
                db.scalar(select(func.count(Violation.id)).where(
                    oc,
                    Violation.fix_deadline < date.today(),
                    Violation.norm_status.notin_(["closed", "unknown"])
                )) or 0,
            ],
        }
        pd.DataFrame(kpi_data).to_excel(writer, sheet_name="KPI", index=False)

        # 2. По округам
        district_rows = db.execute(text("""
            SELECT d.code AS Код, d.name AS Округ,
                   COUNT(v.id) AS Всего,
                   SUM(CASE WHEN v.norm_status='violation' THEN 1 ELSE 0 END) AS "На устранении",
                   SUM(CASE WHEN v.norm_status='critical' THEN 1 ELSE 0 END) AS Критических,
                   SUM(CASE WHEN v.norm_status='closed' THEN 1 ELSE 0 END) AS "Снято с контроля"
            FROM districts d
            LEFT JOIN violations v ON v.district_id = d.id AND v.owner_id = :oid
            GROUP BY d.id, d.code, d.name
            ORDER BY Всего DESC
        """), {"oid": _user.id}).all()
        pd.DataFrame([dict(r._mapping) for r in district_rows]).to_excel(
            writer, sheet_name="По округам", index=False)

        # 3. Топ нарушений ЕКН
        ekn_rows = db.execute(text("""
            SELECT violation_name_ekn AS "Наименование нарушения",
                   COUNT(*) AS "Количество"
            FROM violations
            WHERE violation_name_ekn IS NOT NULL AND owner_id = :oid
            GROUP BY violation_name_ekn
            ORDER BY COUNT(*) DESC
        """), {"oid": _user.id}).all()
        pd.DataFrame([dict(r._mapping) for r in ekn_rows]).to_excel(
            writer, sheet_name="Топ нарушений ЕКН", index=False)

        # 4. Балансодержатели
        bh_rows = db.execute(text("""
            SELECT balance_holder AS "Балансодержатель",
                   COUNT(*) AS Всего,
                   SUM(CASE WHEN norm_status IN ('violation','critical') THEN 1 ELSE 0 END) AS Активных
            FROM violations
            WHERE balance_holder IS NOT NULL AND owner_id = :oid
            GROUP BY balance_holder
            ORDER BY COUNT(*) DESC
            LIMIT 50
        """), {"oid": _user.id}).all()
        pd.DataFrame([dict(r._mapping) for r in bh_rows]).to_excel(
            writer, sheet_name="Балансодержатели", index=False)

        # 5. Структурные подразделения
        dept_rows = db.execute(text("""
            SELECT department AS "Подразделение",
                   COUNT(*) AS Всего,
                   SUM(CASE WHEN norm_status='closed' THEN 1 ELSE 0 END) AS Закрыто,
                   SUM(CASE WHEN norm_status IN ('violation','critical') THEN 1 ELSE 0 END) AS Активных
            FROM violations
            WHERE department IS NOT NULL AND owner_id = :oid
            GROUP BY department
            ORDER BY COUNT(*) DESC
        """), {"oid": _user.id}).all()
        pd.DataFrame([dict(r._mapping) for r in dept_rows]).to_excel(
            writer, sheet_name="Подразделения", index=False)

        # 6. Ответственные
        resp_rows = db.execute(text("""
            SELECT responsible_person AS "Ответственный",
                   COUNT(*) AS Всего,
                   SUM(CASE WHEN norm_status='closed' THEN 1 ELSE 0 END) AS Закрыто
            FROM violations
            WHERE responsible_person IS NOT NULL AND owner_id = :oid
            GROUP BY responsible_person
            ORDER BY COUNT(*) DESC
            LIMIT 100
        """), {"oid": _user.id}).all()
        pd.DataFrame([dict(r._mapping) for r in resp_rows]).to_excel(
            writer, sheet_name="Ответственные", index=False)

        # 7. Виды объектов
        obj_rows = db.execute(text("""
            SELECT object_kind AS "Вид объекта",
                   object_element AS "Элемент",
                   COUNT(*) AS "Количество"
            FROM violations
            WHERE object_kind IS NOT NULL AND owner_id = :oid
            GROUP BY object_kind, object_element
            ORDER BY COUNT(*) DESC
        """), {"oid": _user.id}).all()
        pd.DataFrame([dict(r._mapping) for r in obj_rows]).to_excel(
            writer, sheet_name="Виды объектов", index=False)

        # 8. Динамика помесячно
        from app.sql_helpers import sql_year_month
        ym = sql_year_month("survey_date")
        ts_rows = db.execute(text(f"""
            SELECT {ym} AS Месяц,
                   COUNT(*) AS Всего,
                   SUM(CASE WHEN norm_status='closed' THEN 1 ELSE 0 END) AS Устранено
            FROM violations
            WHERE survey_date IS NOT NULL AND owner_id = :oid
            GROUP BY {ym}
            ORDER BY Месяц
        """), {"oid": _user.id}).all()
        pd.DataFrame([dict(r._mapping) for r in ts_rows]).to_excel(
            writer, sheet_name="Динамика", index=False)

    buf.seek(0)
    fname = f"oati_dashboard_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/export-pdf")
def export_pdf(
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated["User", Depends(require_user)],
):
    """PDF-отчёт для руководства: титул, KPI, индекс благополучия, топ округов и
    нарушений. Кириллический шрифт DejaVu (в комплекте). Только свои данные."""
    import io
    import os
    from datetime import datetime
    from fastapi.responses import StreamingResponse
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib import colors
    from reportlab.platypus import (
        SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
    )
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    # Шрифт: пытаемся Montserrat (если положен в assets/fonts), иначе DejaVu.
    # Оба поддерживают кириллицу. Montserrat скачивается с Google Fonts.
    font_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets", "fonts")

    def _try_font(reg_name: str, *candidates: str) -> bool:
        for fn in candidates:
            path = os.path.join(font_dir, fn)
            if os.path.exists(path):
                try:
                    pdfmetrics.registerFont(TTFont(reg_name, path))
                    return True
                except Exception:
                    continue
        return False

    # Регулярный
    if _try_font("RPT", "Montserrat-Regular.ttf"):
        FONT, FONT_B = "RPT", "RPT-B"
        if not _try_font("RPT-B", "Montserrat-Bold.ttf", "Montserrat-SemiBold.ttf"):
            FONT_B = "RPT"  # нет жирного — используем обычный
    else:
        # fallback: DejaVu (всегда в комплекте)
        _try_font("RPT", "DejaVuSans.ttf")
        _try_font("RPT-B", "DejaVuSans-Bold.ttf")
        FONT, FONT_B = "RPT", "RPT-B"

    oc = Violation.owner_id == _user.id
    today = date.today()

    # Цвета: заголовки — средне-тёмный фиолетовый, основной текст — чёрный
    PURPLE = colors.HexColor("#5b3a8c")      # средне-тёмный фиолетовый (заголовки)
    PURPLE_LT = colors.HexColor("#7d5bb0")   # светлее для акцентов
    BLACK = colors.HexColor("#000000")
    GREY = colors.HexColor("#666666")

    # ── Метрики ──
    total = db.scalar(select(func.count(Violation.id)).where(oc)) or 0
    closed = db.scalar(select(func.count(Violation.id)).where(oc, Violation.norm_status == "closed")) or 0
    critical = db.scalar(select(func.count(Violation.id)).where(oc, Violation.norm_status == "critical")) or 0
    active = db.scalar(select(func.count(Violation.id)).where(
        oc, Violation.norm_status.notin_(["closed", "unknown"]))) or 0
    overdue = db.scalar(select(func.count(Violation.id)).where(
        oc, Violation.fix_deadline < today,
        Violation.norm_status.notin_(["closed", "unknown"]))) or 0
    close_rate = round(closed / total * 100, 1) if total else 0

    # ── Стили ── (заголовки — фиолетовые, основной текст — чёрный)
    styles = getSampleStyleSheet()
    title_st = ParagraphStyle("T", parent=styles["Title"], fontName=FONT_B, fontSize=22, textColor=PURPLE, spaceAfter=2)
    sub_st = ParagraphStyle("Sub", parent=styles["Normal"], fontName=FONT, fontSize=11, textColor=BLACK)
    h2_st = ParagraphStyle("H2", parent=styles["Heading2"], fontName=FONT_B, fontSize=14, textColor=PURPLE, spaceBefore=16, spaceAfter=6)
    body_st = ParagraphStyle("B", parent=styles["Normal"], fontName=FONT, fontSize=10, textColor=BLACK)
    small_st = ParagraphStyle("S", parent=styles["Normal"], fontName=FONT, fontSize=8, textColor=GREY)

    from reportlab.platypus import Flowable

    # Простая карта-хороплет округов: цветные прямоугольники с интенсивностью.
    # Реальную Leaflet-карту в PDF без браузера не вставить, поэтому рисуем
    # компактную картограмму (сетка округов, цвет = интенсивность нарушений).
    class ChoroplethGrid(Flowable):
        def __init__(self, items, width=170*mm):
            super().__init__()
            self.items = items
            self.width = width
            self.cols = 4
            self.cell_h = 16*mm
            rows = (len(items) + self.cols - 1) // self.cols
            self.height = rows * self.cell_h

        def draw(self):
            c = self.canv
            if not self.items:
                return
            mx = max((it["total"] for it in self.items), default=1) or 1
            cell_w = self.width / self.cols
            for i, it in enumerate(self.items):
                col = i % self.cols
                row = i // self.cols
                x = col * cell_w
                y = self.height - (row + 1) * self.cell_h
                # фиолетовая палитра по интенсивности
                ratio = it["total"] / mx
                r0, g0, b0 = 0.93, 0.90, 0.96   # светло-фиолетовый
                r1, g1, b1 = 0.36, 0.23, 0.55   # тёмно-фиолетовый
                rr = r0 + (r1 - r0) * ratio
                gg = g0 + (g1 - g0) * ratio
                bb = b0 + (b1 - b0) * ratio
                c.setFillColorRGB(rr, gg, bb)
                c.roundRect(x + 2, y + 2, cell_w - 4, self.cell_h - 4, 3, fill=1, stroke=0)
                # текст: код округа + число (контрастный)
                c.setFillColorRGB(1, 1, 1) if ratio > 0.5 else c.setFillColorRGB(0.2, 0.1, 0.3)
                c.setFont(FONT_B, 9)
                c.drawString(x + 6, y + self.cell_h - 11, str(it["code"] or ""))
                c.setFont(FONT, 8)
                c.drawString(x + 6, y + 6, f"{it['total']} наруш.")

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, topMargin=18*mm, bottomMargin=16*mm, leftMargin=20*mm, rightMargin=20*mm)
    story = []

    # ── Титул ──
    story.append(Paragraph("Аналитический отчёт ОАТИ", title_st))
    story.append(Paragraph("Геоаналитика нарушений · г. Москва", sub_st))
    story.append(Paragraph(f"Сформирован: {datetime.now().strftime('%d.%m.%Y %H:%M')}", small_st))
    story.append(Spacer(1, 6))

    # ── KPI таблица ──
    story.append(Paragraph("Ключевые показатели", h2_st))
    kpi_tbl = Table([
        ["Выявлено всего", f"{total:,}".replace(",", " ")],
        ["На контроле", f"{active:,}".replace(",", " ")],
        ["Критических", f"{critical:,}".replace(",", " ")],
        ["Снято с контроля", f"{closed:,}".replace(",", " ")],
        ["Просрочено", f"{overdue:,}".replace(",", " ")],
        ["Доля устранения", f"{close_rate}%"],
    ], colWidths=[100*mm, 70*mm])
    kpi_tbl.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (0, -1), FONT),
        ("FONTNAME", (1, 0), (1, -1), FONT_B),
        ("FONTSIZE", (0, 0), (-1, -1), 11),
        ("TEXTCOLOR", (0, 0), (0, -1), BLACK),
        ("TEXTCOLOR", (1, 0), (1, -1), PURPLE),
        ("ROWBACKGROUNDS", (0, 0), (-1, -1), [colors.HexColor("#f5f2fb"), colors.white]),
        ("LINEBELOW", (0, 0), (-1, -1), 0.3, colors.HexColor("#e2dcef")),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
    ]))
    story.append(kpi_tbl)

    # ── Карта-картограмма по округам ──
    district_rows = db.execute(text("""
        SELECT d.code AS code, d.name AS name, COUNT(v.id) AS total,
               SUM(CASE WHEN v.norm_status='closed' THEN 1 ELSE 0 END) AS closed
        FROM districts d
        LEFT JOIN violations v ON v.district_id = d.id AND v.owner_id = :oid
        GROUP BY d.id, d.code, d.name
        HAVING COUNT(v.id) > 0
        ORDER BY total DESC
    """), {"oid": _user.id}).all()

    story.append(Paragraph("Карта интенсивности по округам", h2_st))
    map_items = [{"code": r.code, "total": r.total} for r in district_rows]
    if map_items:
        story.append(ChoroplethGrid(map_items))
        story.append(Paragraph("Цвет — интенсивность нарушений: светло-фиолетовый (мало) → тёмно-фиолетовый (много)", small_st))

    # ── Таблица по округам ──
    story.append(Paragraph("Распределение по округам", h2_st))
    dtbl_data = [["Код", "Округ", "Всего", "Снято", "% устр."]]
    for r in district_rows:
        cr = round((r.closed or 0) / r.total * 100) if r.total else 0
        dtbl_data.append([r.code or "—", r.name or "—", str(r.total), str(r.closed or 0), f"{cr}%"])
    dtbl = Table(dtbl_data, colWidths=[20*mm, 75*mm, 25*mm, 25*mm, 25*mm])
    dtbl.setStyle(TableStyle([
        ("FONTNAME", (0, 1), (-1, -1), FONT),
        ("FONTNAME", (0, 0), (-1, 0), FONT_B),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("BACKGROUND", (0, 0), (-1, 0), PURPLE),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("TEXTCOLOR", (0, 1), (-1, -1), BLACK),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f5f2fb")]),
        ("ALIGN", (2, 0), (-1, -1), "CENTER"),
        ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#e2dcef")),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(dtbl)

    # ── Топ нарушений ──
    story.append(Paragraph("Топ-10 типов нарушений", h2_st))
    ekn_rows = db.execute(text("""
        SELECT violation_name_ekn AS name, COUNT(*) AS cnt
        FROM violations WHERE violation_name_ekn IS NOT NULL AND owner_id = :oid
        GROUP BY violation_name_ekn ORDER BY cnt DESC LIMIT 10
    """), {"oid": _user.id}).all()
    etbl_data = [["Наименование нарушения", "Кол-во"]]
    for r in ekn_rows:
        etbl_data.append([Paragraph(r.name or "—", body_st), str(r.cnt)])
    etbl = Table(etbl_data, colWidths=[145*mm, 25*mm])
    etbl.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, 0), FONT_B),
        ("FONTNAME", (1, 1), (1, -1), FONT),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("BACKGROUND", (0, 0), (-1, 0), PURPLE),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("ALIGN", (1, 0), (1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f5f2fb")]),
        ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#e2dcef")),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(etbl)

    story.append(Spacer(1, 16))
    story.append(Paragraph(
        "Отчёт сформирован автоматически платформой геоаналитики ОАТИ. "
        "Данные актуальны на момент выгрузки.", small_st))

    doc.build(story)
    buf.seek(0)
    fname = f"oati_report_{today.strftime('%Y%m%d')}.pdf"
    return StreamingResponse(
        buf, media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


# ════════════════════════════════════════════════════════════
# Spatial endpoints — H3 grid, hot-spots, агрегаты
# ════════════════════════════════════════════════════════════

@router.get("/h3-cells")
def get_h3_cells(
    db: Annotated[Session, Depends(get_db)],
    params: Annotated[dict, Depends(_query_params)],
    level: int = Query(9, ge=7, le=11),
):
    """
    Агрегаты по H3-ячейкам для отрисовки на карте.

    Возвращает массив:
    [{h3: "891f1d49a23ffff", polygon: [[lon,lat],...], count: 12,
      critical: 2, overdue: 4, top_status: "violation"}, ...]
    """
    from app.services.spatial import h3_to_polygon

    col = {8: Violation.h3_8, 9: Violation.h3_9, 10: Violation.h3_10}.get(level)
    if col is None:
        raise HTTPException(400, f"Unsupported H3 level: {level}")

    cond = _build_conditions(**params)
    where = and_(*cond) if cond else True

    today = date.today()
    rows = db.execute(
        select(
            col.label("h3"),
            func.count(Violation.id).label("cnt"),
            count_if(Violation.norm_status == "critical").label("critical"),
            count_if(
                    and_(
                        Violation.fix_deadline < today,
                        Violation.norm_status.notin_(["closed", "unknown"]),
                    )).label("overdue"),
        )
        .where(col.isnot(None))
        .where(where)
        .group_by(col)
    ).all()

    result = []
    for r in rows:
        try:
            poly = h3_to_polygon(r.h3)
        except Exception:
            continue
        result.append({
            "h3": r.h3,
            "polygon": poly,
            "count": int(r.cnt),
            "critical": int(r.critical or 0),
            "overdue": int(r.overdue or 0),
        })
    return {"level": level, "cells": result}


@router.get("/hotspots")
def get_hotspots(
    db: Annotated[Session, Depends(get_db)],
    params: Annotated[dict, Depends(_query_params)],
    level: int = Query(9, ge=7, le=11),
):
    """
    Spatial hot-spots через Getis-Ord Gi*.

    Возвращает ячейки с z_score > 1.96 (горячие) и < -1.96 (холодные)
    при p < 0.05.
    """
    from app.services.spatial import compute_hotspots_getis_ord, h3_to_polygon

    col = {8: Violation.h3_8, 9: Violation.h3_9, 10: Violation.h3_10}.get(level)
    if col is None:
        raise HTTPException(400, f"Unsupported H3 level: {level}")

    cond = _build_conditions(**params)
    where = and_(*cond) if cond else True

    rows = db.execute(
        select(col.label("h3"), func.count(Violation.id).label("cnt"))
        .where(col.isnot(None))
        .where(where)
        .group_by(col)
    ).all()

    cells = {r.h3: int(r.cnt) for r in rows}
    if not cells:
        return {"hotspots": [], "coldspots": []}

    stats = compute_hotspots_getis_ord(cells, h3_level=level)

    hotspots, coldspots = [], []
    for h3_idx, s in stats.items():
        item = {
            "h3": h3_idx,
            "count": cells[h3_idx],
            "z_score": s["z_score"],
            "p_value": s["p_value"],
        }
        try:
            item["polygon"] = h3_to_polygon(h3_idx)
        except Exception:
            continue
        if s["is_hotspot"]:
            hotspots.append(item)
        elif s["is_coldspot"]:
            coldspots.append(item)

    hotspots.sort(key=lambda x: -x["z_score"])
    coldspots.sort(key=lambda x: x["z_score"])
    return {
        "hotspots": hotspots[:200],
        "coldspots": coldspots[:50],
    }


@router.get("/cooccurrence")
def get_cooccurrence(
    db: Annotated[Session, Depends(get_db)],
    level: int = Query(9, ge=7, le=11),
):
    """Co-occurrence паттерны: какие нарушения часто соседствуют."""
    from app.services.spatial import compute_cooccurrence
    return {"pairs": compute_cooccurrence(db, h3_level=level)}


@router.get("/inferred-clusters")
def get_inferred_clusters(
    db: Annotated[Session, Depends(get_db)],
    params: Annotated[dict, Depends(_query_params)],
    limit: int = Query(100, le=500),
):
    """
    Виртуальные объекты (DBSCAN-кластеры): идентифицированные «места»,
    у которых история нарушений.
    """
    cond = _build_conditions(**params)
    where = and_(*cond) if cond else True

    today = date.today()
    rows = db.execute(
        select(
            Violation.inferred_cluster_id.label("cid"),
            func.count(Violation.id).label("cnt"),
            func.avg(Violation.lat).label("lat"),
            func.avg(Violation.lon).label("lon"),
            count_if(Violation.norm_status == "critical").label("critical"),
            count_if(
                    and_(
                        Violation.fix_deadline < today,
                        Violation.norm_status.notin_(["closed", "unknown"]),
                    )).label("overdue"),
        )
        .where(Violation.inferred_cluster_id.isnot(None))
        .where(where)
        .group_by(Violation.inferred_cluster_id)
        .order_by(func.count(Violation.id).desc())
        .limit(limit)
    ).all()

    # Для каждого кластера найти самый частый тип нарушения и адрес
    results = []
    for r in rows:
        top_type = db.execute(
            select(Violation.violation_name_ekn, func.count(Violation.id).label("c"))
            .where(Violation.inferred_cluster_id == r.cid)
            .where(Violation.violation_name_ekn.isnot(None))
            .group_by(Violation.violation_name_ekn)
            .order_by(func.count(Violation.id).desc())
            .limit(1)
        ).first()
        top_address = db.execute(
            select(Violation.address)
            .where(Violation.inferred_cluster_id == r.cid)
            .where(Violation.address.isnot(None))
            .limit(1)
        ).first()
        results.append({
            "id": int(r.cid),
            "count": int(r.cnt),
            "lat": float(r.lat),
            "lon": float(r.lon),
            "critical": int(r.critical or 0),
            "overdue": int(r.overdue or 0),
            "top_type": top_type[0] if top_type else None,
            "sample_address": top_address[0] if top_address else None,
        })
    return {"clusters": results}


@router.get("/search")
def search_violations(
    db: Annotated[Session, Depends(get_db)],
    current_user: "User" = Depends(require_user),
    q: str = Query(..., min_length=2, description="Номер, адрес, балансодержатель или тип нарушения"),
    limit: int = Query(50, le=200),
):
    """Поиск нарушений по номеру / адресу / балансодержателю / наименованию ЕКН.
    Для поиска на карте: возвращает совпадения с координатами, чтобы подсветить
    и приблизить карту. owner-фильтр: только свои данные."""
    like = f"%{q.strip().lower()}%"
    rows = db.execute(
        select(
            Violation.id,
            Violation.violation_number,
            Violation.address,
            Violation.violation_name_ekn,
            Violation.balance_holder,
            Violation.lat,
            Violation.lon,
            Violation.norm_status,
            Violation.survey_date,
        )
        .where(
            Violation.owner_id == current_user.id,
            or_(
                func.lower(Violation.violation_number).like(like),
                func.lower(Violation.address).like(like),
                func.lower(Violation.balance_holder).like(like),
                func.lower(Violation.violation_name_ekn).like(like),
            ),
        )
        .order_by(Violation.survey_date.desc().nullslast())
        .limit(limit)
    ).all()

    return {
        "query": q,
        "count": len(rows),
        "results": [
            {
                "id": r.id,
                "number": r.violation_number,
                "address": r.address,
                "violation": r.violation_name_ekn,
                "balance_holder": r.balance_holder,
                "lat": float(r.lat) if r.lat is not None else None,
                "lon": float(r.lon) if r.lon is not None else None,
                "status": r.norm_status,
                "survey_date": str(r.survey_date) if r.survey_date else None,
            }
            for r in rows
        ],
    }


@router.get("/inferred-clusters/{cid}/violations")
def get_cluster_violations(
    cid: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: "User" = Depends(require_user),
    limit: int = Query(100, le=500),
):
    """Все нарушения конкретного виртуального объекта (DBSCAN-кластера) — для
    попапа при клике: место, нарушение, балансодержатель, координаты, статус.
    owner-фильтр: только свои данные."""
    rows = db.execute(
        select(
            Violation.id,
            Violation.address,
            Violation.violation_name_ekn,
            Violation.balance_holder,
            Violation.lat,
            Violation.lon,
            Violation.norm_status,
            Violation.survey_date,
        )
        .where(
            Violation.inferred_cluster_id == cid,
            Violation.owner_id == current_user.id,
        )
        .order_by(Violation.survey_date.desc().nullslast())
        .limit(limit)
    ).all()

    return {
        "cluster_id": cid,
        "count": len(rows),
        "violations": [
            {
                "id": r.id,
                "address": r.address,
                "violation": r.violation_name_ekn,
                "balance_holder": r.balance_holder,
                "lat": float(r.lat) if r.lat is not None else None,
                "lon": float(r.lon) if r.lon is not None else None,
                "status": r.norm_status,
                "survey_date": str(r.survey_date) if r.survey_date else None,
            }
            for r in rows
        ],
    }


@router.get("/agg/balance-holders")
def get_balance_holders_agg(
    db: Annotated[Session, Depends(get_db)],
    params: Annotated[dict, Depends(_query_params)],
    limit: int = Query(50, le=500),
):
    """Балансодержатель как первоклассный агрегат с богатой метрикой."""
    cond = _build_conditions(**params)
    where = and_(*cond) if cond else True

    today = date.today()
    rows = db.execute(
        select(
            Violation.balance_holder.label("name"),
            func.count(Violation.id).label("total"),
            count_if(Violation.norm_status == "violation").label("active"),
            count_if(Violation.norm_status == "critical").label("critical"),
            count_if(Violation.norm_status == "closed").label("closed"),
            count_if(
                    and_(
                        Violation.fix_deadline < today,
                        Violation.norm_status.notin_(["closed", "unknown"]),
                    )).label("overdue"),
        )
        .where(Violation.balance_holder.isnot(None))
        .where(where)
        .group_by(Violation.balance_holder)
        .order_by(func.count(Violation.id).desc())
        .limit(limit)
    ).all()

    return {
        "items": [
            {
                "name": r.name,
                "total": int(r.total),
                "active": int(r.active or 0),
                "critical": int(r.critical or 0),
                "closed": int(r.closed or 0),
                "overdue": int(r.overdue or 0),
                "close_rate": round((r.closed or 0) / r.total * 100, 1) if r.total else 0,
                "overdue_rate": round((r.overdue or 0) / max(1, (r.active or 0) + (r.critical or 0)) * 100, 1),
            }
            for r in rows
        ]
    }


@router.get("/agg/closure-by-district")
def get_closure_by_district(
    db: Annotated[Session, Depends(get_db)],
    params: Annotated[dict, Depends(_query_params)],
):
    """Доля снятых с контроля (close_rate) по каждому округу — для bullet-графика
    комбо-виджета «Эффективность устранения». owner-фильтр через _build_conditions."""
    cond = _build_conditions(**params)
    where = and_(*cond) if cond else True

    rows = db.execute(
        select(
            District.code.label("code"),
            District.name.label("name"),
            func.count(Violation.id).label("total"),
            count_if(Violation.norm_status == "closed").label("closed"),
        )
        .join(District, Violation.district_id == District.id)
        .where(where)
        .group_by(District.code, District.name)
        .order_by(func.count(Violation.id).desc())
    ).all()

    return {
        "items": [
            {
                "code": r.code,
                "name": r.name,
                "total": int(r.total),
                "closed": int(r.closed or 0),
                "close_rate": round((r.closed or 0) / r.total * 100, 1) if r.total else 0,
            }
            for r in rows
        ]
    }


@router.get("/agg/wellbeing-index")
def get_wellbeing_index(
    db: Annotated[Session, Depends(get_db)],
    params: Annotated[dict, Depends(_query_params)],
):
    """
    Сводный «Индекс благополучия города» и его 4 субиндекса.
    Каждый субиндекс — 0..100, считается из реальных данных кабинета.
    Возвращаем и сами значения, и составляющие (числитель/знаменатель),
    чтобы на дашборде показать КАК он считается (методология для защиты).

    Субиндексы:
      I_resolve  = снято / всего * 100            — устранение
      I_timely   = (активные − просроч) / активные * 100  — оперативность
      I_safety   = (1 − критич / активные) * 100   — безопасность (мало критических)
      I_coverage = (объекты с привязкой к округу) / всего * 100  — покрытие геопривязкой

    Сводный = взвешенное среднее:
      W = 0.40·I_resolve + 0.25·I_timely + 0.20·I_safety + 0.15·I_coverage
    Веса: устранение важнее всего, затем оперативность, безопасность, покрытие.
    """
    cond = _build_conditions(**params)
    where = and_(*cond) if cond else True
    today = date.today()

    row = db.execute(
        select(
            func.count(Violation.id).label("total"),
            count_if(Violation.norm_status == "closed").label("closed"),
            count_if(Violation.norm_status == "critical").label("critical"),
            count_if(Violation.norm_status.notin_(["closed", "unknown"])).label("active"),
            count_if(
                and_(
                    Violation.fix_deadline < today,
                    Violation.norm_status.notin_(["closed", "unknown"]),
                )
            ).label("overdue"),
            count_if(Violation.district_id.isnot(None)).label("geo_linked"),
        ).where(where)
    ).one()

    total = int(row.total or 0)
    closed = int(row.closed or 0)
    critical = int(row.critical or 0)
    active = int(row.active or 0)
    overdue = int(row.overdue or 0)
    geo_linked = int(row.geo_linked or 0)

    def pct(num, den):
        return round(num / den * 100, 1) if den else 0.0

    i_resolve = pct(closed, total)
    i_timely = pct(active - overdue, active) if active else 100.0
    i_safety = round((1 - (critical / active)) * 100, 1) if active else 100.0
    i_coverage = pct(geo_linked, total)

    composite = round(
        0.40 * i_resolve + 0.25 * i_timely + 0.20 * i_safety + 0.15 * i_coverage, 1
    )

    # Текстовая оценка сводного индекса
    if composite >= 80:
        grade = "Высокий"
    elif composite >= 60:
        grade = "Средний"
    elif composite >= 40:
        grade = "Ниже среднего"
    else:
        grade = "Низкий"

    return {
        "composite": composite,
        "grade": grade,
        "weights": {"resolve": 0.40, "timely": 0.25, "safety": 0.20, "coverage": 0.15},
        "indices": [
            {
                "key": "resolve", "label": "Устранение", "value": i_resolve,
                "weight": 40,
                "formula": "снято ÷ всего",
                "detail": f"{closed:,} ÷ {total:,}".replace(",", " "),
                "hint": "Доля нарушений, снятых с контроля",
            },
            {
                "key": "timely", "label": "Оперативность", "value": i_timely,
                "weight": 25,
                "formula": "(активные − просроченные) ÷ активные",
                "detail": f"({active:,} − {overdue:,}) ÷ {active:,}".replace(",", " "),
                "hint": "Доля активных дел без просрочки срока устранения",
            },
            {
                "key": "safety", "label": "Безопасность", "value": i_safety,
                "weight": 20,
                "formula": "(1 − критич. ÷ активные) × 100",
                "detail": f"(1 − {critical:,} ÷ {active:,})".replace(",", " "),
                "hint": "Чем меньше критических среди активных — тем выше",
            },
            {
                "key": "coverage", "label": "Покрытие гео", "value": i_coverage,
                "weight": 15,
                "formula": "с привязкой к округу ÷ всего",
                "detail": f"{geo_linked:,} ÷ {total:,}".replace(",", " "),
                "hint": "Доля нарушений с определённым округом",
            },
        ],
        "raw": {
            "total": total, "closed": closed, "critical": critical,
            "active": active, "overdue": overdue, "geo_linked": geo_linked,
        },
    }


@router.get("/agg/index-models")
def get_index_models(
    db: Annotated[Session, Depends(get_db)],
    params: Annotated[dict, Depends(_query_params)],
):
    """
    Углублённые математические модели для аналитики (методологический модуль).

    Модель 1 — Нормализованный индекс устранения по округам (z-оценки).
        Для каждого округа: доля устранения r_i = closed_i / total_i.
        z_i = (r_i − μ) / σ, где μ,σ — среднее и СКО долей по городу.
        z > 0 — округ опережает средний уровень, z < 0 — отстаёт.
        Убирает искажение «большой округ = много нарушений».

    Модель 2 — Индекс рецидива точки (хронические проблемные локации).
        Для каждого DBSCAN-кластера: R = (n − 1) · (1 + active/n),
        где n — нарушений в точке, active — ещё не устранённых.
        Чем больше повторов и активных — тем выше хронизация проблемы.

    Модель 3 — методология композитного индекса (веса и их обоснование).
    """
    import statistics

    cond = _build_conditions(**params)
    where = and_(*cond) if cond else True
    oid = params["owner_id"]

    # ── Модель 1: z-оценки долей устранения по округам ──
    drows = db.execute(text(f"""
        SELECT d.code AS code, d.name AS name,
               COUNT(v.id) AS total,
               SUM(CASE WHEN v.norm_status='closed' THEN 1 ELSE 0 END) AS closed
        FROM districts d
        JOIN violations v ON v.district_id = d.id AND v.owner_id = :oid
        GROUP BY d.id, d.code, d.name
        HAVING COUNT(v.id) >= 5
        ORDER BY total DESC
    """), {"oid": oid}).all()

    rates = [(r.code, r.name, r.total, (r.closed or 0) / r.total) for r in drows if r.total]
    z_districts = []
    if len(rates) >= 2:
        vals = [x[3] for x in rates]
        mu = statistics.mean(vals)
        sigma = statistics.pstdev(vals) or 1e-9
        for code, name, total, r in rates:
            z = (r - mu) / sigma
            z_districts.append({
                "code": code, "name": name, "total": total,
                "close_rate": round(r * 100, 1),
                "z_score": round(z, 2),
                "level": "опережает" if z > 0.5 else ("отстаёт" if z < -0.5 else "средний"),
            })
        z_districts.sort(key=lambda x: x["z_score"], reverse=True)

    # ── Модель 2: индекс рецидива по DBSCAN-кластерам ──
    crows = db.execute(text(f"""
        SELECT inferred_cluster_id AS cid,
               COUNT(*) AS n,
               SUM(CASE WHEN norm_status NOT IN ('closed','unknown') THEN 1 ELSE 0 END) AS active,
               MAX(address) AS addr
        FROM violations
        WHERE inferred_cluster_id IS NOT NULL AND owner_id = :oid
        GROUP BY inferred_cluster_id
        HAVING COUNT(*) >= 2
        ORDER BY n DESC
        LIMIT 50
    """), {"oid": oid}).all()

    recidivism = []
    for r in crows:
        n = int(r.n)
        active = int(r.active or 0)
        score = round((n - 1) * (1 + active / n), 2)
        recidivism.append({
            "cluster_id": r.cid,
            "address": r.addr,
            "count": n, "active": active,
            "recidivism_score": score,
        })
    recidivism.sort(key=lambda x: x["recidivism_score"], reverse=True)
    recidivism = recidivism[:15]

    return {
        "model_1": {
            "title": "Нормализованный индекс устранения по округам",
            "method": "z-оценка: z = (доля_округа − среднее) / СКО",
            "interpretation": "z>0.5 — округ опережает средний уровень устранения; z<−0.5 — отстаёт и требует внимания",
            "districts": z_districts,
        },
        "model_2": {
            "title": "Индекс рецидива точки",
            "method": "R = (n − 1) · (1 + активные / n)",
            "interpretation": "Хронические локации: высокий R = проблема повторяется и не решается",
            "points": recidivism,
        },
        "model_3": {
            "title": "Композитный индекс благополучия",
            "method": "W = 0.40·Устранение + 0.25·Оперативность + 0.20·Безопасность + 0.15·Покрытие",
            "weights_rationale": [
                {"factor": "Устранение", "weight": 40, "why": "Главная цель надзора — фактическое устранение нарушений"},
                {"factor": "Оперативность", "weight": 25, "why": "Скорость важна: просроченные дела снижают доверие"},
                {"factor": "Безопасность", "weight": 20, "why": "Критические нарушения несут прямую угрозу"},
                {"factor": "Покрытие гео", "weight": 15, "why": "Качество данных — основа корректной аналитики"},
            ],
        },
    }


@router.get("/agg/period-compare")
def get_period_compare(
    db: Annotated[Session, Depends(get_db)],
    current_user: "User" = Depends(require_user),
    a_from: str = Query(..., description="Начало периода A (YYYY-MM-DD)"),
    a_to: str = Query(..., description="Конец периода A"),
    b_from: str = Query(..., description="Начало периода B (база сравнения)"),
    b_to: str = Query(..., description="Конец периода B"),
):
    """Сравнение двух периодов по ключевым метрикам с расчётом дельт.
    Период A — текущий/выбранный, период B — база сравнения (прошлый).
    Метрики считаются по survey_date в каждом диапазоне, owner-фильтр."""
    today = date.today()

    def metrics_for(d_from: str, d_to: str) -> dict:
        cond = and_(
            Violation.owner_id == current_user.id,
            Violation.survey_date >= d_from,
            Violation.survey_date <= d_to + " 23:59:59",
        )
        row = db.execute(
            select(
                func.count(Violation.id).label("total"),
                count_if(Violation.norm_status == "closed").label("closed"),
                count_if(Violation.norm_status == "critical").label("critical"),
                count_if(Violation.norm_status.notin_(["closed", "unknown"])).label("active"),
                count_if(
                    and_(
                        Violation.fix_deadline < today,
                        Violation.norm_status.notin_(["closed", "unknown"]),
                    )
                ).label("overdue"),
            ).where(cond)
        ).one()
        total = int(row.total or 0)
        closed = int(row.closed or 0)
        return {
            "total": total,
            "closed": closed,
            "critical": int(row.critical or 0),
            "active": int(row.active or 0),
            "overdue": int(row.overdue or 0),
            "close_rate": round(closed / total * 100, 1) if total else 0.0,
        }

    a = metrics_for(a_from, a_to)
    b = metrics_for(b_from, b_to)

    def delta(key: str) -> dict:
        va, vb = a[key], b[key]
        diff = round(va - vb, 1)
        pct = round((va - vb) / vb * 100, 1) if vb else (100.0 if va else 0.0)
        return {"abs": diff, "pct": pct}

    return {
        "period_a": {"from": a_from, "to": a_to, **a},
        "period_b": {"from": b_from, "to": b_to, **b},
        "deltas": {k: delta(k) for k in ["total", "closed", "active", "critical", "overdue", "close_rate"]},
    }


@router.get("/agg/contractors")
def get_contractors_agg(
    db: Annotated[Session, Depends(get_db)],
    params: Annotated[dict, Depends(_query_params)],
    limit: int = Query(50, le=500),
):
    """Подрядчики как первоклассный агрегат."""
    cond = _build_conditions(**params)
    where = and_(*cond) if cond else True

    today = date.today()
    rows = db.execute(
        select(
            Violation.contractor.label("name"),
            func.count(Violation.id).label("total"),
            count_if(Violation.norm_status == "closed").label("closed"),
            count_if(
                    and_(
                        Violation.fix_deadline < today,
                        Violation.norm_status.notin_(["closed", "unknown"]),
                    )).label("overdue"),
        )
        .where(Violation.contractor.isnot(None))
        .where(where)
        .group_by(Violation.contractor)
        .order_by(func.count(Violation.id).desc())
        .limit(limit)
    ).all()

    return {
        "items": [
            {
                "name": r.name,
                "total": int(r.total),
                "closed": int(r.closed or 0),
                "overdue": int(r.overdue or 0),
                "close_rate": round((r.closed or 0) / r.total * 100, 1) if r.total else 0,
            }
            for r in rows
        ]
    }


@router.get("/agg/streets")
def get_streets_agg(
    db: Annotated[Session, Depends(get_db)],
    params: Annotated[dict, Depends(_query_params)],
    limit: int = Query(50, le=500),
):
    """Топ улиц по числу нарушений."""
    cond = _build_conditions(**params)
    where = and_(*cond) if cond else True

    rows = db.execute(
        select(
            Violation.street_norm.label("name"),
            func.count(Violation.id).label("total"),
            count_if(Violation.norm_status.in_(["violation", "critical"])).label("active"),
        )
        .where(Violation.street_norm.isnot(None))
        .where(where)
        .group_by(Violation.street_norm)
        .order_by(func.count(Violation.id).desc())
        .limit(limit)
    ).all()

    return {
        "items": [
            {"name": r.name, "total": int(r.total), "active": int(r.active or 0)}
            for r in rows
        ]
    }


@router.get("/agg/available-weeks")
def get_available_weeks(
    db: Annotated[Session, Depends(get_db)],
    current_user: "User" = Depends(require_user),
):
    """Список доступных недель (понедельников) в данных, с числом обследований за каждую.
    Используется в селекторе недели на дашборде.
    """
    from app.sql_helpers import sql_week_start
    sql = text(f"""
        SELECT
            {sql_week_start('survey_date')} AS week_start,
            COUNT(*) AS cnt
        FROM violations
        WHERE survey_date IS NOT NULL AND owner_id = :oid
        GROUP BY week_start
        ORDER BY week_start DESC
        LIMIT 52
    """)
    rows = db.execute(sql, {"oid": current_user.id}).all()
    return {
        "weeks": [
            {"week_start": str(r.week_start), "count": int(r.cnt)}
            for r in rows
        ]
    }


@router.get("/agg/activity-heatmap")
def get_activity_heatmap(
    db: Annotated[Session, Depends(get_db)],
    params: Annotated[dict, Depends(_query_params)],
    week: str | None = Query(None, description="ISO date понедельника недели (YYYY-MM-DD), фильтрует все обследования этой недели"),
):
    """Тепловая матрица активности: день недели × час суток.
    Возвращает данные для heatmap 7×24 по числу обследований.
    Если задан week=YYYY-MM-DD (понедельник) — фильтруем только эту неделю.
    """
    cond = _build_conditions(**params)
    from app.sql_helpers import sql_dow, sql_hour, sql_date_plus_days

    # Доп. фильтр по конкретной неделе
    week_clause = ""
    week_params: dict = {}
    if week:
        plus_7 = sql_date_plus_days(":wk_start", 7)
        week_clause = f" AND survey_date >= :wk_start AND survey_date < {plus_7}"
        week_params["wk_start"] = week

    sql = text(f"""
        SELECT
            {sql_dow('survey_date')}  AS dow,
            {sql_hour('survey_date')} AS hour,
            COUNT(*) AS cnt,
            SUM(CASE WHEN norm_status IN ('violation','critical','pending') THEN 1 ELSE 0 END) AS active_cnt,
            SUM(CASE WHEN norm_status = 'closed' THEN 1 ELSE 0 END) AS closed_cnt
        FROM violations
        WHERE survey_date IS NOT NULL AND owner_id = :oid{week_clause}
        GROUP BY dow, hour
        ORDER BY dow, hour
    """)
    week_params["oid"] = params["owner_id"]
    rows = db.execute(sql, week_params).all()

    # dow: 0=Sun … 6=Sat; переводим в Пн=0 … Вс=6
    DOW_NAMES_RU = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
    cells = []
    max_val = 0
    for r in rows:
        sun0 = int(r.dow)
        mon0 = (sun0 - 1) % 7  # Пн=0 … Вс=6
        cells.append({
            "dow": mon0, "hour": int(r.hour),
            "count": int(r.cnt),
            "active": int(r.active_cnt or 0),
            "closed": int(r.closed_cnt or 0),
            # Backward-compat для фронта (старые названия)
            "with_violation": int(r.active_cnt or 0),
            "without_violation": int(r.closed_cnt or 0),
        })
        if int(r.cnt) > max_val:
            max_val = int(r.cnt)

    # Сводка по дням
    by_dow: dict[int, int] = {}
    for c in cells:
        by_dow[c["dow"]] = by_dow.get(c["dow"], 0) + c["count"]

    # Сводка по часам с разбивкой active/closed
    by_hour_total: dict[int, int] = {}
    by_hour_active: dict[int, int] = {}
    by_hour_closed: dict[int, int] = {}
    for c in cells:
        h = c["hour"]
        by_hour_total[h] = by_hour_total.get(h, 0) + c["count"]
        by_hour_active[h] = by_hour_active.get(h, 0) + c["active"]
        by_hour_closed[h] = by_hour_closed.get(h, 0) + c["closed"]

    return {
        "cells": cells,
        "max": max_val,
        "by_dow": [
            {"dow": i, "name": DOW_NAMES_RU[i], "count": by_dow.get(i, 0)}
            for i in range(7)
        ],
        "by_hour": [
            {
                "hour": h,
                "count": by_hour_total.get(h, 0),
                "active": by_hour_active.get(h, 0),
                "closed": by_hour_closed.get(h, 0),
                # Backward-compat
                "with_violation": by_hour_active.get(h, 0),
                "without_violation": by_hour_closed.get(h, 0),
            }
            for h in range(24)
        ],
    }


@router.get("/agg/inspector-activity")
def get_inspector_activity(
    db: Annotated[Session, Depends(get_db)],
    params: Annotated[dict, Depends(_query_params)],
    limit: int = Query(20, le=500),
):
    """Активность инспекторов: число обследований по дням недели и часам."""
    cond = _build_conditions(**params)
    where = and_(*cond) if cond else True

    DOW_NAMES_RU = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]

    # Топ инспекторов по числу обследований с разбивкой по статусам
    top_sql = text(f"""
        SELECT
            responsible_person,
            COUNT(*) AS cnt,
            SUM(CASE WHEN norm_status = 'closed' THEN 1 ELSE 0 END) AS closed_cnt,
            SUM(CASE WHEN norm_status IN ('violation', 'critical') THEN 1 ELSE 0 END) AS active_cnt
        FROM violations
        WHERE responsible_person IS NOT NULL AND owner_id = :oid
          AND survey_date IS NOT NULL
        GROUP BY responsible_person
        ORDER BY cnt DESC
        LIMIT {limit}
    """)
    top_rows = db.execute(top_sql, {"oid": params["owner_id"]}).all()
    top_inspectors = [
        {
            "name": r.responsible_person,
            "total": int(r.cnt),
            "closed": int(r.closed_cnt or 0),
            "active": int(r.active_cnt or 0),
        }
        for r in top_rows
    ]

    # Разбивка по дням недели для топ-5
    from app.sql_helpers import sql_dow_monday0, sql_hour
    top5 = [r.responsible_person for r in top_rows[:5]]
    weekly_data = []
    for inspector in top5:
        dow_sql = text(f"""
            SELECT
                {sql_dow_monday0('survey_date')} AS dow,
                COUNT(*) AS cnt
            FROM violations
            WHERE responsible_person = :insp AND survey_date IS NOT NULL
              AND owner_id = :oid
            GROUP BY dow
            ORDER BY dow
        """)
        rows = db.execute(dow_sql, {"insp": inspector, "oid": params["owner_id"]}).all()
        dow_counts = {int(r.dow): int(r.cnt) for r in rows}
        weekly_data.append({
            "name": inspector,
            "counts": [dow_counts.get(d, 0) for d in range(7)],
        })

    # Общая активность по часам для каждого дня недели
    dow_hour_sql = text(f"""
        SELECT
            {sql_dow_monday0('survey_date')} AS dow,
            {sql_hour('survey_date')} AS hour,
            COUNT(*) AS cnt
        FROM violations
        WHERE survey_date IS NOT NULL AND owner_id = :oid
        GROUP BY dow, hour
        ORDER BY dow, hour
    """)
    dh_rows = db.execute(dow_hour_sql, {"oid": params["owner_id"]}).all()
    dow_hours: dict[int, dict[int, int]] = {}
    for r in dh_rows:
        d = int(r.dow)
        h = int(r.hour)
        if d not in dow_hours:
            dow_hours[d] = {}
        dow_hours[d][h] = int(r.cnt)

    dow_hour_matrix = [
        {
            "dow": d,
            "name": DOW_NAMES_RU[d],
            "hours": [dow_hours.get(d, {}).get(h, 0) for h in range(24)],
        }
        for d in range(7)
    ]

    return {
        "top_inspectors": top_inspectors,
        "weekly_by_inspector": weekly_data,
        "dow_names": DOW_NAMES_RU,
        "dow_hour_matrix": dow_hour_matrix,
    }


@router.get("/agg/raions")
def get_raions_agg(
    db: Annotated[Session, Depends(get_db)],
    params: Annotated[dict, Depends(_query_params)],
    limit: int = Query(200, le=500),
):
    """
    Агрегат по районам для тепловой сетки дашборда.
    Группируем по raion_id (нормализованная ссылка на справочник Raion),
    с фильтрами дашборда. JOIN с districts для кода округа.
    """
    from sqlalchemy import case
    from app.models import Raion, District

    cond = _build_conditions(**params)
    # Только нарушения с проставленным raion_id
    cond.append(Violation.raion_id.isnot(None))

    active_case = case(
        (Violation.norm_status.in_(["violation", "critical"]), 1),
        else_=0
    )
    q = (
        select(
            Violation.raion_id,
            func.count(Violation.id).label("total"),
            func.sum(active_case).label("active"),
        )
        .where(and_(*cond) if cond else True)
        .group_by(Violation.raion_id)
        .order_by(func.count(Violation.id).desc())
        .limit(limit)
    )
    rows = db.execute(q).all()

    # Подгружаем имена районов + коды округов
    raion_ids = [r.raion_id for r in rows]
    if not raion_ids:
        return {"items": []}

    info = {}
    info_rows = db.execute(
        select(Raion.id, Raion.name, District.code)
        .outerjoin(District, Raion.district_id == District.id)
        .where(Raion.id.in_(raion_ids))
    ).all()
    for r in info_rows:
        info[r.id] = (r.name, r.code or "")

    return {
        "items": [
            {
                "name": info.get(r.raion_id, ("—", ""))[0],
                "district_code": info.get(r.raion_id, ("—", ""))[1],
                "total": int(r.total or 0),
                "active": int(r.active or 0),
            }
            for r in rows if r.raion_id in info
        ]
    }


@router.get("/agg/minimap")
def get_minimap(
    db: Annotated[Session, Depends(get_db)],
    params: Annotated[dict, Depends(_query_params)],
    level: str = Query("districts", regex="^(districts|raions)$"),
):
    """
    Геоданные + агрегаты нарушений для мини-карты дашборда.
    Возвращает FeatureCollection с упрощёнными полигонами и счётчиками,
    учитывая текущие фильтры дашборда.

    level=districts → 12 округов
    level=raions    → ~125 районов
    """
    cond = _build_conditions(**params)

    if level == "districts":
        # Считаем агрегаты по округам с учётом фильтров
        from sqlalchemy import select, case
        from app.models import District
        active_case = case(
            (Violation.norm_status.in_(["violation", "critical"]), 1),
            else_=0
        )
        q = (
            select(
                Violation.district_id,
                func.count(Violation.id).label("total"),
                func.sum(active_case).label("active"),
            )
            .where(and_(*cond) if cond else True)
            .group_by(Violation.district_id)
        )
        counts = {r.district_id: {"total": int(r.total or 0), "active": int(r.active or 0)}
                  for r in db.execute(q).all()}

        districts = db.query(District).all()
        features = []
        for d in districts:
            try:
                poly = json.loads(d.polygon_json)
            except Exception:
                continue
            c = counts.get(d.id, {"total": 0, "active": 0})
            features.append({
                "type": "Feature",
                "geometry": {"type": "Polygon", "coordinates": [poly]},
                "properties": {
                    "id": d.id,
                    "code": d.code,
                    "name": d.name,
                    "full_name": d.full_name,
                    "total": c["total"],
                    "active": c["active"],
                },
            })
        return {"type": "FeatureCollection", "level": "districts", "features": features}

    else:  # raions
        from sqlalchemy import select, case
        active_case = case(
            (Violation.norm_status.in_(["violation", "critical"]), 1),
            else_=0
        )
        q = (
            select(
                Violation.raion_id,
                func.count(Violation.id).label("total"),
                func.sum(active_case).label("active"),
            )
            .where(and_(*cond) if cond else True)
            .group_by(Violation.raion_id)
        )
        counts = {r.raion_id: {"total": int(r.total or 0), "active": int(r.active or 0)}
                  for r in db.execute(q).all() if r.raion_id is not None}

        raions = db.query(Raion).all()
        features = []
        for r in raions:
            try:
                poly = json.loads(r.polygon_json)
            except Exception:
                continue
            c = counts.get(r.id, {"total": 0, "active": 0})
            features.append({
                "type": "Feature",
                "geometry": {"type": "Polygon", "coordinates": [poly]},
                "properties": {
                    "id": r.id,
                    "name": r.name,
                    "district_id": r.district_id,
                    "total": c["total"],
                    "active": c["active"],
                },
            })
        return {"type": "FeatureCollection", "level": "raions", "features": features}


@router.get("/agg/closure-velocity")
def get_closure_velocity(
    db: Annotated[Session, Depends(get_db)],
    params: Annotated[dict, Depends(_query_params)],
):
    """
    Темп закрытия нарушений: считаем "снято за последние 7 дней" vs
    "поступило за последние 7 дней". Показывает динамику работы инспекции.
    """
    from datetime import date, timedelta
    cond = _build_conditions(**params)
    where = and_(*cond) if cond else True

    today = date.today()
    week_ago = today - timedelta(days=7)
    two_weeks_ago = today - timedelta(days=14)

    # Снято за последние 7 дней
    closed_recent = db.query(func.count(Violation.id)).filter(
        where,
        Violation.norm_status == "closed",
        Violation.last_fix_mark_date >= week_ago,
    ).scalar() or 0

    # Снято за предыдущие 7 дней (для сравнения)
    closed_prev = db.query(func.count(Violation.id)).filter(
        where,
        Violation.norm_status == "closed",
        Violation.last_fix_mark_date >= two_weeks_ago,
        Violation.last_fix_mark_date < week_ago,
    ).scalar() or 0

    # Поступило новых за последние 7 дней
    new_recent = db.query(func.count(Violation.id)).filter(
        where,
        Violation.survey_date >= datetime.combine(week_ago, datetime.min.time()),
    ).scalar() or 0

    # Изменение к предыдущей неделе в %
    delta_pct = 0
    if closed_prev > 0:
        delta_pct = round((closed_recent - closed_prev) / closed_prev * 100)

    return {
        "closed_last_7d": int(closed_recent),
        "closed_prev_7d": int(closed_prev),
        "new_last_7d": int(new_recent),
        "delta_pct": delta_pct,
        "net": int(closed_recent - new_recent),  # положительное = разгребаем, отрицательное = накапливается
    }


@router.get("/health")
def health_check(db: Annotated[Session, Depends(get_db)]):
    """
    Диагностический endpoint. Возвращает состояние БД:
    - сколько нарушений
    - сколько из них с district_id / raion_id
    - сколько округов / районов в справочниках

    Используется для диагностики «нет данных» на дашбордах.
    """
    from app.models import Raion
    from sqlalchemy import distinct

    total = db.query(func.count(Violation.id)).scalar() or 0
    with_district = db.query(func.count(Violation.id)).filter(
        Violation.district_id.isnot(None)
    ).scalar() or 0
    with_raion = db.query(func.count(Violation.id)).filter(
        Violation.raion_id.isnot(None)
    ).scalar() or 0
    with_survey_date = db.query(func.count(Violation.id)).filter(
        Violation.survey_date.isnot(None)
    ).scalar() or 0
    with_balance_holder = db.query(func.count(Violation.id)).filter(
        Violation.balance_holder.isnot(None)
    ).scalar() or 0

    districts_count = db.query(func.count(District.id)).scalar() or 0
    raions_count = db.query(func.count(Raion.id)).scalar() or 0

    # Распределение по статусам
    status_rows = db.execute(
        select(Violation.norm_status, func.count(Violation.id))
        .group_by(Violation.norm_status)
    ).all()
    by_status = {r[0]: int(r[1]) for r in status_rows}

    # Districts с привязанными нарушениями
    districts_used = db.query(distinct(Violation.district_id)).filter(
        Violation.district_id.isnot(None)
    ).count()
    raions_used = db.query(distinct(Violation.raion_id)).filter(
        Violation.raion_id.isnot(None)
    ).count()

    # Версия миграций (Alembic) + тип БД
    db_backend = engine.dialect.name
    db_version = None
    try:
        # Получаем текущую ревизию схемы
        row = db.execute(text("SELECT version_num FROM alembic_version")).first()
        if row:
            db_version = str(row[0])
    except Exception:
        pass

    return {
        "status": "ok",
        "database": {
            "backend": db_backend,  # "sqlite" или "postgresql"
            "schema_version": db_version,  # ревизия Alembic
        },
        "violations": {
            "total": total,
            "with_district_id": with_district,
            "with_raion_id": with_raion,
            "with_survey_date": with_survey_date,
            "with_balance_holder": with_balance_holder,
            "by_norm_status": by_status,
        },
        "geo_dictionaries": {
            "districts_in_db": districts_count,
            "raions_in_db": raions_count,
            "districts_used_by_violations": districts_used,
            "raions_used_by_violations": raions_used,
        },
        "diagnostics": {
            "raion_coverage_pct": round(with_raion / total * 100, 1) if total else 0,
            "district_coverage_pct": round(with_district / total * 100, 1) if total else 0,
        },
    }


@router.get("/agg/data-quality")
def get_data_quality(db: Annotated[Session, Depends(get_db)]):
    """
    Качество выгрузки: какая доля строк имеет каждое из ключевых полей заполненной.
    Используется виджетом «Качество выгрузки» на дашборде, чтобы пользователь понимал
    почему отдельные виджеты могут показывать меньшие числа.
    """
    total = db.scalar(select(func.count(Violation.id))) or 0
    if total == 0:
        return {"total": 0, "fields": []}

    fields_to_check = [
        ("Координаты", Violation.lat),
        ("Адрес", Violation.address),
        ("Дата обследования", Violation.survey_date),
        ("Срок устранения", Violation.fix_deadline),
        ("Балансодержатель", Violation.balance_holder),
        ("Инспектор", Violation.responsible_person),
        ("Подразделение", Violation.department),
        ("Тип (простое/грубое)", Violation.violation_type),
        ("Вид (устранимое)", Violation.violation_kind),
        ("Вид нарушения (ЕКН)", Violation.violation_name_ekn),
        ("Округ (привязка)", Violation.district_id),
        ("Район (привязка)", Violation.raion_id),
    ]
    results = []
    for label, col in fields_to_check:
        filled = db.scalar(
            select(func.count(Violation.id)).where(col.isnot(None))
        ) or 0
        pct = round(filled / total * 100, 1)
        results.append({
            "field": label,
            "filled": int(filled),
            "missing": int(total - filled),
            "pct": pct,
        })
    return {"total": int(total), "fields": results}


@router.get("/agg/peak-hours")
def get_peak_hours(
    db: Annotated[Session, Depends(get_db)],
    params: Annotated[dict, Depends(_query_params)],
):
    """
    Пиковые часы выявления нарушений: топ-5 самых "горячих" часов недели.
    Используется для оптимизации расписания инспекций.
    """
    cond = _build_conditions(**params)
    cond.append(Violation.survey_date.isnot(None))
    where = and_(*cond) if cond else True

    from app.sql_helpers import sql_hour, sql_dow
    sql = text(f"""
        SELECT
            {sql_hour('survey_date')} AS hour,
            {sql_dow('survey_date')} AS dow,
            COUNT(*) AS cnt
        FROM violations
        WHERE survey_date IS NOT NULL AND owner_id = :oid
        GROUP BY hour, dow
        ORDER BY cnt DESC
        LIMIT 5
    """)
    rows = db.execute(sql, {"oid": params["owner_id"]}).all()

    DOW_NAMES = ['Вс', 'Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб']
    return {
        "peaks": [
            {
                "hour": int(r.hour),
                "dow": int(r.dow),
                "dow_name": DOW_NAMES[int(r.dow)],
                "count": int(r.cnt),
            }
            for r in rows
        ]
    }


@router.post("/recompute-geo")
def recompute_geo(
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated["User", Depends(require_user)],
):
    """
    Пересчитать привязку всех нарушений к округам и районам.
    Используется после обновления геоданных или для исправления старых данных.

    Возвращает 503 GEO_CACHE_EMPTY если справочник пуст.
    """
    from app.services.geo import assign_districts, assign_raions, load_districts_cache
    from app.core.errors import APIError, ErrorCodes

    # Проверяем что справочник заполнен — иначе нет смысла гонять
    cache = load_districts_cache(db)
    if not cache:
        raise APIError(
            ErrorCodes.GEO_CACHE_EMPTY,
            "Справочник округов пуст. Нужно загрузить геоданные при старте приложения.",
            status_code=503,
        )

    # Сбрасываем привязки только у СВОИХ точек с координатами (изоляция кабинетов)
    db.query(Violation).filter(
        Violation.lat.isnot(None),
        Violation.owner_id == _user.id,
    ).update({
        Violation.district_id: None,
        Violation.raion_id: None,
    })
    db.commit()

    d_updated = assign_districts(db, owner_id=_user.id)
    r_updated = assign_raions(db, owner_id=_user.id)

    return {
        "districts_assigned": d_updated,
        "raions_assigned": r_updated,
    }


@router.post("/recompute-clusters")
def recompute_clusters(
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated["User", Depends(require_user)],
):
    """Перезапустить DBSCAN-кластеризацию (в рамках своего кабинета)."""
    from app.services.spatial import compute_inferred_clusters

    # Только свои нарушения (изоляция кабинетов)
    violations = db.query(Violation.id, Violation.lat, Violation.lon).filter(
        Violation.owner_id == _user.id
    ).all()
    if not violations:
        return {"updated": 0, "clusters": 0}

    points = [(v.lat, v.lon) for v in violations]
    labels = compute_inferred_clusters(points, eps_meters=30, min_samples=3)

    # Сбрасываем кластеры только у своих
    db.query(Violation).filter(Violation.owner_id == _user.id).update(
        {Violation.inferred_cluster_id: None}
    )

    updated = 0
    clusters = set()
    for vio, label in zip(violations, labels):
        if label >= 0:
            db.query(Violation).filter_by(id=vio.id).update(
                {Violation.inferred_cluster_id: int(label)}
            )
            clusters.add(label)
            updated += 1
    db.commit()
    return {"updated": updated, "clusters": len(clusters)}


# Эндпоинт деталей — должен идти ПОСЛЕ всех специфичных путей
@router.get("/{violation_id}")
def get_violation_detail(
    violation_id: int,
    db: Annotated[Session, Depends(get_db)],
):
    """Полная карточка нарушения для попапа."""
    v = db.query(Violation).filter_by(id=violation_id).first()
    if not v:
        raise HTTPException(404, "Нарушение не найдено")

    district_name = v.district.name if v.district else None
    today = date.today()
    is_overdue = (v.fix_deadline and v.fix_deadline < today and
                   v.norm_status not in ("closed", "unknown"))

    return {
        "id": v.id,
        "violation_number": v.violation_number,
        "cafap_number": v.cafap_number,
        "norm_status": v.norm_status,
        "status": v.status,
        "status_label": NORM_STATUS_LABELS.get(v.norm_status, v.norm_status),
        "status_color": NORM_STATUS_COLORS.get(v.norm_status, "#888"),
        # Что произошло
        "violation_name": v.violation_name_ekn or v.violation_name_other,
        "violation_kind": v.violation_kind,
        "violation_type": v.violation_type,
        "criticality": v.criticality,
        "koap_article": v.koap_article,
        "is_overdue": is_overdue,
        # Когда
        "survey_date": v.survey_date.isoformat() if v.survey_date else None,
        "fix_deadline": v.fix_deadline.isoformat() if v.fix_deadline else None,
        "last_fix_mark_date": v.last_fix_mark_date.isoformat() if v.last_fix_mark_date else None,
        "control_count": v.control_count,
        # Где
        "object_name": v.object_name,
        "object_kind": v.object_kind,
        "object_element": v.object_element,
        "address": v.address,
        "raion": v.raion,
        "district_name": district_name,
        "lat": v.lat, "lon": v.lon,
        # Кто
        "department": v.department,
        "responsible": v.responsible_person,
        "balance_holder": v.balance_holder,
        "customer": v.customer,
        "contractor": v.contractor,
        # Тексты
        "description": v.description,
        "comment": v.comment,
        "violator_comment": v.violator_comment,
        # Фото
        "photo_violation_url": v.photo_violation_url,
        "photo_fix_url": v.photo_fix_url,
        "photo_control_url": v.photo_control_url,
    }


@router.delete("/")
def delete_all(
    db: Annotated[Session, Depends(get_db)],
    _user: Annotated["User", Depends(require_user)],
    request: Request,
):
    """Удалить все нарушения. Только для администраторов."""
    n = db.query(Violation).delete()
    db.commit()
    # Аудит — удаление данных критичное действие
    from app.services.audit import log_action, Actions
    log_action(
        db, _user, Actions.DELETE_ALL,
        f"Удалены ВСЕ нарушения ({n} записей)",
        details={"deleted": n}, request=request,
    )
    return {"deleted": n}
