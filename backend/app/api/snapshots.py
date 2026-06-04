"""
API снепшотов — шеринг застывших данных дашборда по публичной ссылке.

POST   /api/snapshots          — создать снепшот (требует логина)
GET    /api/snapshots/{token}  — получить снепшот (ПУБЛИЧНО, без логина)
GET    /api/snapshots          — список своих снепшотов (требует логина)
DELETE /api/snapshots/{token}  — отозвать снепшот (требует логина/админа)

Снепшот замораживает результат /stats + /geojson + ключевых агрегатов
в JSON. Получатель открывает /s/{token} — рендерится без живой БД.
"""
import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.deps import require_user, get_current_user
from app.core.errors import APIError, ErrorCodes
from app.core.logging import get_logger
from app.database import get_db
from app.models import Snapshot, User

log = get_logger(__name__)

router = APIRouter(prefix="/api/snapshots", tags=["snapshots"])


class CreateSnapshotRequest(BaseModel):
    title: str | None = None
    filters_summary: str | None = None
    payload: dict  # замороженные данные дашборда (собирает фронтенд)
    expires_days: int | None = 30  # None = бессрочно


class SnapshotMeta(BaseModel):
    token: str
    title: str | None
    filters_summary: str | None
    created_by_name: str | None
    created_at: datetime
    expires_at: datetime | None
    is_active: bool
    view_count: int

    class Config:
        from_attributes = True


@router.post("")
def create_snapshot(
    body: CreateSnapshotRequest,
    user: Annotated[User, Depends(require_user)],
    request: Request,
    db: Annotated[Session, Depends(get_db)],
):
    """
    Создаёт снепшот. Требует логина.
    Фронтенд передаёт уже собранный payload (данные всех виджетов),
    чтобы не дублировать логику агрегации.
    """
    # Ограничение размера payload — защита от злоупотреблений (макс ~5 МБ)
    payload_str = json.dumps(body.payload, ensure_ascii=False)
    if len(payload_str) > 5 * 1024 * 1024:
        raise APIError(
            ErrorCodes.INVALID_INPUT,
            "Снепшот слишком большой (> 5 МБ). Примените фильтры чтобы уменьшить объём данных.",
            status_code=413,
        )

    token = secrets.token_urlsafe(24)  # ~32 символа, не угадывается
    expires_at = None
    if body.expires_days:
        expires_at = datetime.now(timezone.utc) + timedelta(days=body.expires_days)

    snapshot = Snapshot(
        token=token,
        title=body.title,
        filters_summary=body.filters_summary,
        payload_json=payload_str,
        created_by_id=user.id,
        created_by_name=user.full_name or user.username,
        expires_at=expires_at,
        is_active=True,
    )
    db.add(snapshot)
    db.commit()

    log.info("Snapshot created by %s: token=%s", user.username, token[:8])
    from app.services.audit import log_action, Actions
    log_action(
        db, user, Actions.SNAPSHOT_CREATE,
        f"Создан снепшот: {body.title or 'без названия'}",
        details={"token": token[:8], "expires_days": body.expires_days},
        request=request,
    )
    return {
        "token": token,
        "url": f"/s/{token}",
        "expires_at": expires_at.isoformat() if expires_at else None,
    }


@router.get("/{token}")
def get_snapshot(token: str, db: Annotated[Session, Depends(get_db)]):
    """
    Получить снепшот по токену. ПУБЛИЧНО — без логина.
    Это и есть смысл снепшота: поделиться с тем у кого нет аккаунта.
    """
    snapshot = db.query(Snapshot).filter(Snapshot.token == token).first()
    if not snapshot or not snapshot.is_active:
        raise APIError(
            ErrorCodes.NOT_FOUND,
            "Снепшот не найден или был отозван",
            status_code=404,
        )

    # Проверка срока
    if snapshot.expires_at:
        exp = snapshot.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp < datetime.now(timezone.utc):
            raise APIError(
                "SNAPSHOT_EXPIRED",
                "Срок действия ссылки истёк",
                status_code=410,  # Gone
            )

    # Инкремент просмотров
    snapshot.view_count += 1
    db.commit()

    return {
        "title": snapshot.title,
        "filters_summary": snapshot.filters_summary,
        "created_by_name": snapshot.created_by_name,
        "created_at": snapshot.created_at.isoformat(),
        "payload": json.loads(snapshot.payload_json),
    }


@router.get("")
def list_snapshots(
    user: Annotated[User, Depends(require_user)],
    db: Annotated[Session, Depends(get_db)],
):
    """Список снепшотов. Админ видит все, пользователь — только свои."""
    q = db.query(Snapshot)
    if user.role != "admin":
        q = q.filter(Snapshot.created_by_id == user.id)
    snapshots = q.order_by(Snapshot.created_at.desc()).limit(100).all()
    return {"snapshots": [SnapshotMeta.model_validate(s).model_dump() for s in snapshots]}


@router.delete("/{token}")
def revoke_snapshot(
    token: str,
    user: Annotated[User, Depends(require_user)],
    db: Annotated[Session, Depends(get_db)],
):
    """Отозвать снепшот (деактивировать). Только владелец или админ."""
    snapshot = db.query(Snapshot).filter(Snapshot.token == token).first()
    if not snapshot:
        raise APIError(ErrorCodes.NOT_FOUND, "Снепшот не найден", status_code=404)

    if user.role != "admin" and snapshot.created_by_id != user.id:
        raise APIError(
            "FORBIDDEN",
            "Можно отзывать только свои снепшоты",
            status_code=403,
        )

    snapshot.is_active = False
    db.commit()
    log.info("Snapshot revoked by %s: token=%s", user.username, token[:8])
    return {"ok": True}
