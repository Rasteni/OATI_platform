"""
API управления пользователями.

Все endpoints требуют логина:
  GET  /api/users               — список (admin only)
  POST /api/users               — создать (admin only)
  PATCH /api/users/{id}         — изменить (admin only, кроме своего собственного пароля)
  DELETE /api/users/{id}        — удалить (admin only, нельзя удалить себя)
  POST /api/users/me/password   — сменить свой пароль (любой залогиненный)

Все мутации логируются в audit_log.
"""
import re
from datetime import datetime
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.auth import hash_password, verify_password
from app.core.deps import require_admin, require_user
from app.core.errors import APIError, ErrorCodes
from app.core.logging import get_logger
from app.database import get_db
from app.models import User

log = get_logger(__name__)

router = APIRouter(prefix="/api/users", tags=["users"])


# Валидация username: латиница/цифры/подчёркивания, 3-32 символа
USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.-]{3,32}$")
MIN_PASSWORD_LEN = 8


class UserCreate(BaseModel):
    username: str = Field(..., min_length=3, max_length=32)
    password: str = Field(..., min_length=MIN_PASSWORD_LEN, max_length=128)
    full_name: str | None = Field(None, max_length=255)
    email: str | None = Field(None, max_length=255)
    role: str = Field("user", pattern="^(admin|user)$")


class UserUpdate(BaseModel):
    # Все поля опциональны — патчим только то что прислали
    password: str | None = Field(None, min_length=MIN_PASSWORD_LEN, max_length=128)
    full_name: str | None = Field(None, max_length=255)
    email: str | None = Field(None, max_length=255)
    role: str | None = Field(None, pattern="^(admin|user)$")
    is_active: bool | None = None


class PasswordChange(BaseModel):
    old_password: str
    new_password: str = Field(..., min_length=MIN_PASSWORD_LEN, max_length=128)


class UserOut(BaseModel):
    id: int
    username: str
    full_name: str | None
    email: str | None
    role: str
    is_active: bool
    created_at: datetime | None
    last_login_at: datetime | None

    class Config:
        from_attributes = True


def _validate_username(username: str):
    if not USERNAME_RE.match(username):
        raise APIError(
            ErrorCodes.INVALID_INPUT,
            "Логин может содержать только латиницу, цифры, _ . - (длина 3-32)",
            status_code=400,
        )


@router.get("")
def list_users(
    _admin: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
):
    """Список всех пользователей. Только admin."""
    users = db.query(User).order_by(User.created_at.desc()).all()
    return {"users": [UserOut.model_validate(u).model_dump() for u in users]}


@router.post("", response_model=UserOut)
def create_user(
    body: UserCreate,
    admin: Annotated[User, Depends(require_admin)],
    request: Request,
    db: Annotated[Session, Depends(get_db)],
):
    """Создать пользователя. Только admin."""
    from app.services.audit import log_action, Actions

    _validate_username(body.username)

    # Проверка уникальности
    existing = db.query(User).filter(User.username == body.username).first()
    if existing:
        raise APIError(
            ErrorCodes.DUPLICATE,
            f"Пользователь {body.username!r} уже существует",
            status_code=409,
        )

    user = User(
        username=body.username,
        password_hash=hash_password(body.password),
        full_name=body.full_name,
        email=body.email,
        role=body.role,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    log.info("Admin %r created user %r (role=%s)", admin.username, user.username, user.role)
    log_action(
        db, admin, Actions.USER_CREATE,
        f"Создан пользователь: {user.username} (роль: {user.role})",
        details={"target_user_id": user.id, "target_username": user.username, "role": user.role},
        request=request,
    )
    return UserOut.model_validate(user)


@router.patch("/{user_id}", response_model=UserOut)
def update_user(
    user_id: int,
    body: UserUpdate,
    admin: Annotated[User, Depends(require_admin)],
    request: Request,
    db: Annotated[Session, Depends(get_db)],
):
    """Изменить пользователя. Только admin."""
    from app.services.audit import log_action, Actions

    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise APIError(ErrorCodes.NOT_FOUND, "Пользователь не найден", status_code=404)

    # Защита: нельзя себя самого разжаловать или деактивировать
    # (иначе можно случайно потерять последнего админа)
    if user.id == admin.id:
        if body.role and body.role != "admin":
            raise APIError(
                ErrorCodes.FORBIDDEN,
                "Нельзя сменить себе роль (попроси другого админа)",
                status_code=403,
            )
        if body.is_active is False:
            raise APIError(
                ErrorCodes.FORBIDDEN,
                "Нельзя деактивировать себя",
                status_code=403,
            )

    changes = {}
    if body.password is not None:
        user.password_hash = hash_password(body.password)
        changes["password"] = "changed"
    if body.full_name is not None:
        user.full_name = body.full_name
        changes["full_name"] = body.full_name
    if body.email is not None:
        user.email = body.email or None
        changes["email"] = body.email
    if body.role is not None:
        user.role = body.role
        changes["role"] = body.role
    if body.is_active is not None:
        user.is_active = body.is_active
        changes["is_active"] = body.is_active

    db.commit()
    db.refresh(user)

    log.info("Admin %r updated user %r: %s", admin.username, user.username, changes)
    log_action(
        db, admin, Actions.USER_UPDATE,
        f"Изменён пользователь: {user.username} ({', '.join(changes.keys())})",
        details={"target_user_id": user.id, "target_username": user.username, "changes": list(changes.keys())},
        request=request,
    )
    return UserOut.model_validate(user)


@router.delete("/{user_id}")
def delete_user(
    user_id: int,
    admin: Annotated[User, Depends(require_admin)],
    request: Request,
    db: Annotated[Session, Depends(get_db)],
):
    """Удалить пользователя. Только admin. Нельзя удалить себя."""
    from app.services.audit import log_action, Actions

    if user_id == admin.id:
        raise APIError(
            ErrorCodes.FORBIDDEN,
            "Нельзя удалить себя",
            status_code=403,
        )

    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise APIError(ErrorCodes.NOT_FOUND, "Пользователь не найден", status_code=404)

    username = user.username  # сохраняем до удаления

    # Явно удаляем нарушения этого владельца перед удалением пользователя.
    # На Postgres это сделал бы FK ON DELETE CASCADE, но на SQLite (демо-режим)
    # FK не создаётся, поэтому удаляем вручную — иначе остались бы «осиротевшие»
    # нарушения. Работает на обеих СУБД.
    from app.models import Violation
    db.query(Violation).filter(Violation.owner_id == user_id).delete()

    db.delete(user)
    db.commit()

    log.info("Admin %r deleted user %r", admin.username, username)
    log_action(
        db, admin, Actions.USER_UPDATE,  # используем общий action
        f"Удалён пользователь: {username}",
        details={"target_username": username, "action": "delete"},
        request=request,
    )
    return {"ok": True, "deleted_username": username}


@router.post("/me/password")
def change_own_password(
    body: PasswordChange,
    user: Annotated[User, Depends(require_user)],
    request: Request,
    db: Annotated[Session, Depends(get_db)],
):
    """
    Сменить свой пароль. Любой залогиненный пользователь.
    Требует подтверждения старого пароля — защита от смены через украденную cookie.
    """
    from app.services.audit import log_action, Actions

    if not verify_password(body.old_password, user.password_hash):
        log.warning("User %r entered wrong old password when changing", user.username)
        raise APIError(
            ErrorCodes.INVALID_CREDENTIALS,
            "Старый пароль неверен",
            status_code=401,
        )

    user.password_hash = hash_password(body.new_password)
    db.commit()

    log.info("User %r changed own password", user.username)
    log_action(
        db, user, Actions.USER_UPDATE,
        "Сменил собственный пароль",
        details={"self_password_change": True},
        request=request,
    )
    return {"ok": True}


# ═══════════════════════════════════════════════════════════════
# Самостоятельная регистрация (опциональна, включается через env).
#
# Внимание: открытая регистрация — это компромисс. Любой может создать
# аккаунт. На этапе демо / раннего внедрения это удобно (не надо
# вручную раздавать доступы), но при полноценном внедрении в госструктуру
# рекомендуется выключить (ALLOW_PUBLIC_REGISTRATION=false) и создавать
# юзеров только через admin UI.
#
# Защиты которые остаются включёнными даже при открытой регистрации:
#   - Новый аккаунт всегда role=user (никогда не admin)
#   - Rate-limit на /login защищает от перебора паролей
#   - Email опционален, без верификации (т.к. нет SMTP)
# ═══════════════════════════════════════════════════════════════
def _registration_enabled() -> bool:
    import os
    return os.environ.get("ALLOW_PUBLIC_REGISTRATION", "false").lower() in ("true", "1", "yes")


class PublicRegisterRequest(BaseModel):
    username: str = Field(..., min_length=3, max_length=32)
    password: str = Field(..., min_length=MIN_PASSWORD_LEN, max_length=128)
    full_name: str | None = Field(None, max_length=255)
    email: str | None = Field(None, max_length=255)


# Отдельный router без префикса /api/users — регистрация логически
# часть auth, доступна без логина, поэтому отдельный путь /api/auth/register
register_router = APIRouter(prefix="/api/auth", tags=["auth"])


@register_router.get("/registration-enabled")
def is_registration_enabled():
    """
    Проверка для фронтенда — показывать ли ссылку «Зарегистрироваться»
    в форме логина. Публичный endpoint, без логина.
    """
    return {"enabled": _registration_enabled()}


@register_router.post("/register", response_model=UserOut)
def public_register(
    body: PublicRegisterRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
):
    """
    Самостоятельная регистрация нового пользователя с ролью `user`.

    Доступна без логина, но только если ALLOW_PUBLIC_REGISTRATION=true.
    Аккаунт получает роль user, активен сразу. Никаких прав админа.
    """
    from app.services.audit import log_action, Actions

    if not _registration_enabled():
        raise APIError(
            ErrorCodes.FORBIDDEN,
            "Регистрация отключена. Обратитесь к администратору для создания аккаунта.",
            status_code=403,
        )

    _validate_username(body.username)

    # Уникальность
    existing = db.query(User).filter(User.username == body.username).first()
    if existing:
        raise APIError(
            ErrorCodes.DUPLICATE,
            f"Логин {body.username!r} уже занят",
            status_code=409,
        )

    user = User(
        username=body.username,
        password_hash=hash_password(body.password),
        full_name=body.full_name,
        email=body.email,
        role="user",       # фиксированно — admin через регистрацию не получить
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    log.info("Public registration: new user %r", user.username)
    log_action(
        db, None, Actions.USER_CREATE,
        f"Самостоятельная регистрация: {user.username}",
        details={
            "target_user_id": user.id,
            "target_username": user.username,
            "via": "public_registration",
        },
        request=request,
        username=user.username,  # пишем нового юзера как actor
    )
    return UserOut.model_validate(user)
