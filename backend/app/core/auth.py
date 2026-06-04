"""
Аутентификация: хеширование паролей и JWT-токены.

Пароли: bcrypt (passlib).
Токены: JWT через python-jose. Хранятся в HTTPOnly cookie для защиты от XSS.

Конфигурация через env:
- SECRET_KEY — обязательная для прода, иначе раскрывает риски подделки токенов
- JWT_EXPIRE_MINUTES — время жизни токена (default 8 часов = смена работы)
- AUTH_REQUIRED — true для прода. Если false, GET endpoints открытые.
"""
import os
from datetime import datetime, timedelta, timezone
from typing import Optional

from jose import JWTError, jwt
from passlib.context import CryptContext

from app.core.logging import get_logger

log = get_logger(__name__)


# bcrypt — стандарт для хеширования паролей
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


# ════════════════════════════════════════════════════════════════
# Настройки
# ════════════════════════════════════════════════════════════════
SECRET_KEY = os.environ.get("SECRET_KEY", "")
JWT_ALGORITHM = "HS256"
JWT_EXPIRE_MINUTES = int(os.environ.get("JWT_EXPIRE_MINUTES", "480"))  # 8 часов

# Если AUTH_REQUIRED=true — GET endpoints тоже требуют логина (полный закрытый режим).
# Если false (default для dev) — GET открыты, только мутирующие защищены.
AUTH_REQUIRED = os.environ.get("AUTH_REQUIRED", "false").lower() in ("true", "1", "yes")

# Cookie name
COOKIE_NAME = "oati_token"


def _ensure_secret() -> str:
    """В проде SECRET_KEY обязателен. В dev — генерим временный."""
    if SECRET_KEY:
        return SECRET_KEY
    # Dev fallback — но логируем предупреждение
    log.warning(
        "SECRET_KEY not set! Using dev fallback. "
        "Set SECRET_KEY env variable for production."
    )
    return "dev-secret-do-not-use-in-production-please-set-SECRET_KEY"


# ════════════════════════════════════════════════════════════════
# Пароли
# ════════════════════════════════════════════════════════════════
def hash_password(plain: str) -> str:
    """Хеширует пароль через bcrypt."""
    return pwd_context.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    """Проверяет пароль. Возвращает False на любую ошибку (плохой hash и т.д.)."""
    try:
        return pwd_context.verify(plain, hashed)
    except Exception:
        return False


# ════════════════════════════════════════════════════════════════
# JWT токены
# ════════════════════════════════════════════════════════════════
def create_access_token(user_id: int, username: str, role: str, district_id: Optional[int] = None) -> str:
    """
    Создаёт JWT-токен с полезной нагрузкой.

    В токене хранится только id и роль — это значит что **изменение роли**
    не вступит в силу до следующего логина (или до истечения токена).
    """
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "username": username,
        "role": role,
        "district_id": district_id,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=JWT_EXPIRE_MINUTES)).timestamp()),
    }
    return jwt.encode(payload, _ensure_secret(), algorithm=JWT_ALGORITHM)


def decode_token(token: str) -> Optional[dict]:
    """Декодирует JWT. None при невалидном/просроченном."""
    try:
        return jwt.decode(token, _ensure_secret(), algorithms=[JWT_ALGORITHM])
    except JWTError:
        return None
