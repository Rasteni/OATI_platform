"""
Auth endpoints: /api/auth/login, /api/auth/logout, /api/auth/me.

POST /api/auth/login    { username, password } → 200 + cookie
POST /api/auth/logout   → 200, очищает cookie
GET  /api/auth/me       → текущий пользователь или 401
"""
import os
from datetime import datetime, timezone
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.auth import (
    COOKIE_NAME, JWT_EXPIRE_MINUTES,
    create_access_token, verify_password,
)
from app.core.deps import get_current_user, require_user
from app.core.errors import APIError, ErrorCodes
from app.core.logging import get_logger
from app.database import get_db
from app.models import User

log = get_logger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])


# Cookie настройки — Secure требует HTTPS, в dev (через localhost) можно отключить
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "false").lower() in ("true", "1", "yes")

# Rate limiting для /login: сколько попыток за какое окно (защита от перебора)
LOGIN_MAX_ATTEMPTS = int(os.environ.get("LOGIN_MAX_ATTEMPTS", "10"))
LOGIN_WINDOW_SECONDS = int(os.environ.get("LOGIN_WINDOW_SECONDS", "300"))  # 5 минут


class LoginRequest(BaseModel):
    username: str
    password: str


class UserOut(BaseModel):
    id: int
    username: str
    full_name: str | None = None
    email: str | None = None
    role: str
    district_id: int | None = None
    is_active: bool

    class Config:
        from_attributes = True


@router.post("/login")
def login(
    body: LoginRequest,
    response: Response,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
):
    """
    Логин по логину и паролю. Ставит HTTPOnly cookie с JWT.

    Возвращает данные пользователя (без пароля).
    401 при невалидных credentials.
    429 при превышении лимита попыток (защита от перебора).
    """
    from app.services.audit import log_action, Actions
    from app.core.ratelimit import check_rate_limit, reset_rate_limit

    # Rate limiting по IP: максимум попыток за окно.
    # Защита от перебора паролей. Настраивается через env.
    client_ip = request.client.host if request.client else "unknown"
    xff = request.headers.get("X-Forwarded-For")
    if xff:
        client_ip = xff.split(",")[0].strip()
    rl_key = f"login:{client_ip}"
    allowed, retry_after = check_rate_limit(
        rl_key, max_attempts=LOGIN_MAX_ATTEMPTS, window_seconds=LOGIN_WINDOW_SECONDS
    )
    if not allowed:
        log.warning("Rate limit exceeded for login from IP=%s", client_ip)
        log_action(
            db, None, Actions.LOGIN_FAILED,
            f"Превышен лимит попыток входа (IP {client_ip})",
            status="failure", request=request, username=body.username,
        )
        raise APIError(
            "RATE_LIMITED",
            f"Слишком много попыток входа. Повторите через {retry_after} сек.",
            status_code=429,
        )

    user = db.query(User).filter(User.username == body.username.strip()).first()

    # Намеренно не различаем "пользователь не найден" и "пароль неверный"
    # — иначе можно перебирать логины. Всегда одно общее сообщение.
    if not user or not user.is_active or not verify_password(body.password, user.password_hash):
        log.warning("Failed login attempt for username=%r", body.username)
        log_action(
            db, None, Actions.LOGIN_FAILED,
            f"Неудачная попытка входа: {body.username}",
            status="failure", request=request, username=body.username,
        )
        raise APIError(
            "INVALID_CREDENTIALS",
            "Неверный логин или пароль",
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    # Успешный вход — сбрасываем счётчик попыток для этого IP
    reset_rate_limit(rl_key)

    # Обновляем last_login_at
    user.last_login_at = datetime.now(timezone.utc)
    db.commit()

    # JWT в cookie
    token = create_access_token(
        user_id=user.id,
        username=user.username,
        role=user.role,
        district_id=user.district_id,
    )
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=JWT_EXPIRE_MINUTES * 60,
        httponly=True,
        secure=COOKIE_SECURE,
        samesite="lax",
    )
    log.info("User %r logged in (role=%s)", user.username, user.role)
    log_action(db, user, Actions.LOGIN, f"Вход в систему", request=request)
    return UserOut.model_validate(user)


@router.post("/logout")
def logout(response: Response):
    """Удаляет cookie с токеном. Не требует авторизации."""
    response.delete_cookie(key=COOKIE_NAME)
    return {"ok": True}


@router.get("/me", response_model=UserOut)
def me(user: Annotated[User, Depends(require_user)]):
    """Текущий пользователь. 401 если не залогинен."""
    return user


@router.get("/status")
def auth_status(user: Annotated[Optional[User], Depends(get_current_user)]):
    """
    Проверка статуса (не бросает 401). Для фронта чтобы понять,
    залогинен ли пользователь без обработки ошибки.

    Также возвращает auth_required — UI знает нужно ли сразу показывать login.
    """
    from app.core.auth import AUTH_REQUIRED
    if user:
        return {
            "authenticated": True,
            "user": UserOut.model_validate(user).model_dump(),
            "auth_required": AUTH_REQUIRED,
        }
    return {
        "authenticated": False,
        "user": None,
        "auth_required": AUTH_REQUIRED,
    }
