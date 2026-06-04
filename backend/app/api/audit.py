"""
API просмотра журнала аудита. Только для администраторов.

GET /api/audit          — список записей с фильтрами и пагинацией
GET /api/audit/actions  — список доступных типов действий (для фильтра в UI)
"""
import json
from datetime import datetime
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.deps import require_admin
from app.database import get_db
from app.models import AuditLog, User

router = APIRouter(prefix="/api/audit", tags=["audit"])


@router.get("")
def list_audit(
    _admin: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
    action: Optional[str] = Query(None, description="Фильтр по типу действия"),
    username: Optional[str] = Query(None, description="Фильтр по пользователю"),
    status: Optional[str] = Query(None, description="success / failure"),
    limit: int = Query(100, le=500),
    offset: int = Query(0, ge=0),
):
    """Журнал аудита с фильтрами. Сортировка: новые сверху."""
    q = db.query(AuditLog)
    if action:
        q = q.filter(AuditLog.action == action)
    if username:
        q = q.filter(AuditLog.username == username)
    if status:
        q = q.filter(AuditLog.status == status)

    total = q.count()
    rows = q.order_by(AuditLog.created_at.desc()).offset(offset).limit(limit).all()

    items = []
    for r in rows:
        details = None
        if r.details_json:
            try:
                details = json.loads(r.details_json)
            except Exception:
                details = None
        items.append({
            "id": r.id,
            "username": r.username,
            "action": r.action,
            "description": r.description,
            "details": details,
            "status": r.status,
            "ip_address": r.ip_address,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        })

    return {"total": total, "limit": limit, "offset": offset, "items": items}


@router.get("/actions")
def list_actions(
    _admin: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
):
    """Уникальные типы действий в журнале — для выпадающего фильтра в UI."""
    from sqlalchemy import distinct
    rows = db.query(distinct(AuditLog.action)).all()
    return {"actions": sorted(r[0] for r in rows if r[0])}
