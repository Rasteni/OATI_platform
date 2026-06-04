"""API округов и районов Москвы."""
import json
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select, func, and_
from sqlalchemy.orm import Session

from app.database import get_db
from app.core.deps import require_user
from app.models import District, Raion, Violation, User

router = APIRouter(prefix="/api/districts", tags=["districts"])


# ─────────────────────── Округа ───────────────────────

@router.get("/")
def list_districts(db: Annotated[Session, Depends(get_db)], user: Annotated[User, Depends(require_user)]):
    rows = db.execute(
        select(
            District.id, District.code, District.name, District.full_name,
            func.count(Violation.id).label("cnt"),
        )
        .outerjoin(Violation, and_(Violation.district_id == District.id, Violation.owner_id == user.id))
        .group_by(District.id, District.code, District.name, District.full_name)
        .order_by(District.code)
    ).all()
    return [
        {"id": r.id, "code": r.code, "name": r.name,
         "full_name": r.full_name, "objects_count": r.cnt}
        for r in rows
    ]


@router.get("/geojson")
def districts_geojson(db: Annotated[Session, Depends(get_db)], user: Annotated[User, Depends(require_user)]):
    rows = db.execute(
        select(
            District.id, District.code, District.name, District.full_name,
            District.polygon_json,
            func.count(Violation.id).label("cnt"),
        )
        .outerjoin(Violation, and_(Violation.district_id == District.id, Violation.owner_id == user.id))
        .group_by(District.id, District.code, District.name, District.full_name, District.polygon_json)
    ).all()
    features = []
    for r in rows:
        polygon = json.loads(r.polygon_json)
        features.append({
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": [polygon]},
            "properties": {
                "id": r.id, "code": r.code, "name": r.name,
                "full_name": r.full_name, "count": r.cnt,
            },
        })
    return {"type": "FeatureCollection", "features": features}


# ─────────────────────── Районы ───────────────────────

@router.get("/raions")
def list_raions(db: Annotated[Session, Depends(get_db)], user: Annotated[User, Depends(require_user)]):
    rows = db.execute(
        select(
            Raion.id, Raion.name, Raion.district_id,
            District.code.label("district_code"),
            District.name.label("district_name"),
            func.count(Violation.id).label("cnt"),
        )
        .outerjoin(District, Raion.district_id == District.id)
        .outerjoin(Violation, and_(Violation.raion_id == Raion.id, Violation.owner_id == user.id))
        .group_by(Raion.id, Raion.name, Raion.district_id, District.code, District.name)
        .order_by(Raion.name)
    ).all()
    return [
        {
            "id": r.id, "name": r.name,
            "district_id": r.district_id,
            "district_code": r.district_code,
            "district_name": r.district_name,
            "objects_count": int(r.cnt or 0),
        }
        for r in rows
    ]


@router.get("/raions/geojson")
def raions_geojson(db: Annotated[Session, Depends(get_db)], user: Annotated[User, Depends(require_user)]):
    rows = db.execute(
        select(
            Raion.id, Raion.name, Raion.district_id, Raion.polygon_json,
            District.code.label("district_code"),
            func.count(Violation.id).label("cnt"),
        )
        .outerjoin(District, Raion.district_id == District.id)
        .outerjoin(Violation, and_(Violation.raion_id == Raion.id, Violation.owner_id == user.id))
        # PostgreSQL требует все неагрегированные колонки в GROUP BY (SQLite прощал).
        .group_by(Raion.id, Raion.name, Raion.district_id, Raion.polygon_json, District.code)
    ).all()
    features = []
    for r in rows:
        try:
            polygon = json.loads(r.polygon_json)
        except Exception:
            continue
        features.append({
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": [polygon]},
            "properties": {
                "id": r.id, "name": r.name,
                "district_id": r.district_id,
                "district_code": r.district_code,
                "count": int(r.cnt or 0),
            },
        })
    return {"type": "FeatureCollection", "features": features}
