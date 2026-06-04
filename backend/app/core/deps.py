"""
Зависимости FastAPI для аутентификации.

Использование в endpoints:

    @router.post("/import/file")
    def import_file(
        user: Annotated[User, Depends(require_admin)],
        ...
    ):
        # Только админ может импортировать

    @router.get("/objects/stats")
    def stats(
        user: Annotated[Optional[User], Depends(get_current_user)],
        ...
    ):
        # user может быть None в публичном режиме
        # — но если AUTH_REQUIRED=true, это станет require_user

Зависимости:
- get_current_user: возвращает User или None (опциональная)
- require_user: 401 если не залогинен
- require_admin: 401 или 403 если не админ
"""
from typing import Annotated, Optional

from fastapi import Depends, Request, status
from sqlalchemy.orm import Session

from app.core.auth import COOKIE_NAME, decode_token, AUTH_REQUIRED
from app.core.errors import APIError, ErrorCodes
from app.database import get_db
from app.models import User


def _extract_token(request: Request) -> Optional[str]:
    """
    Берёт токен сначала из cookie, потом из заголовка Authorization: Bearer.
    Cookie приоритетней — это основной механизм для веб-UI.
    """
    token = request.cookies.get(COOKIE_NAME)
    if token:
        return token
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        return auth_header[7:]
    return None


def get_current_user(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
) -> Optional[User]:
    """
    Возвращает текущего пользователя или None если не залогинен.
    Не бросает ошибок — endpoint сам решает что делать с None.
    """
    token = _extract_token(request)
    if not token:
        return None
    payload = decode_token(token)
    if not payload:
        return None
    user_id_str = payload.get("sub")
    if not user_id_str:
        return None
    try:
        user_id = int(user_id_str)
    except (TypeError, ValueError):
        return None
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        return None
    return user


def require_user(
    user: Annotated[Optional[User], Depends(get_current_user)],
) -> User:
    """Требует залогиненного пользователя. 401 иначе."""
    if user is None:
        raise APIError(
            ErrorCodes.NOT_FOUND if False else "AUTH_REQUIRED",
            "Требуется авторизация",
            status_code=status.HTTP_401_UNAUTHORIZED,
        )
    return user


def require_admin(
    user: Annotated[User, Depends(require_user)],
) -> User:
    """Требует роль admin. 403 если другая роль."""
    if user.role != "admin":
        raise APIError(
            "FORBIDDEN",
            f"Доступ запрещён. Требуется роль: admin (ваша: {user.role})",
            status_code=status.HTTP_403_FORBIDDEN,
        )
    return user


def get_user_or_public(
    user: Annotated[Optional[User], Depends(get_current_user)],
) -> Optional[User]:
    """
    Для GET endpoints. Возвращает User если залогинен.
    В режиме AUTH_REQUIRED=true бросает 401 если не залогинен.
    В публичном режиме (default) возвращает None.
    """
    if user is None and AUTH_REQUIRED:
        raise APIError(
            "AUTH_REQUIRED",
            "Требуется авторизация. Приложение в режиме закрытого доступа.",
            status_code=status.HTTP_401_UNAUTHORIZED,
        )
    return user
