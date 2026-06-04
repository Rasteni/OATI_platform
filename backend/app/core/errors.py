"""
Единая схема ошибок API.

Все ошибки возвращаются в формате:
  {
    "ok": false,
    "error_code": "GEO_CACHE_EMPTY",
    "message": "Кеш районов не загружен",
    "details": {...}  // опционально
  }

Фронтенд может надёжно различать ошибки по error_code без парсинга текста.
"""
from typing import Any

from fastapi import HTTPException, Request, status
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field

from app.core.logging import get_logger, request_id_ctx

log = get_logger(__name__)


class ErrorResponse(BaseModel):
    """Pydantic-схема для документации в Swagger."""
    ok: bool = False
    error_code: str = Field(..., description="Машиночитаемый код ошибки (UPPER_SNAKE_CASE)")
    message: str = Field(..., description="Человекочитаемое описание (на русском)")
    details: dict[str, Any] | None = None


class APIError(HTTPException):
    """
    Базовый класс для всех ошибок приложения.
    Используется так:
        raise APIError("GEO_CACHE_EMPTY", "Кеш районов не загружен", status_code=503)
    """
    def __init__(
        self,
        error_code: str,
        message: str,
        status_code: int = 400,
        details: dict[str, Any] | None = None,
    ):
        self.error_code = error_code
        self.message = message
        self.details = details
        super().__init__(status_code=status_code, detail=message)


# Каталог стандартных ошибок — добавляй сюда новые, не выдумывай в коде
class ErrorCodes:
    # 4xx — пользовательские ошибки
    INVALID_INPUT = "INVALID_INPUT"
    VALIDATION_FAILED = "VALIDATION_FAILED"
    NOT_FOUND = "NOT_FOUND"
    DUPLICATE = "DUPLICATE"

    # 4xx — аутентификация и авторизация
    AUTH_REQUIRED = "AUTH_REQUIRED"
    INVALID_CREDENTIALS = "INVALID_CREDENTIALS"
    FORBIDDEN = "FORBIDDEN"
    RATE_LIMITED = "RATE_LIMITED"
    SNAPSHOT_EXPIRED = "SNAPSHOT_EXPIRED"

    # 4xx — импорт
    IMPORT_BAD_FORMAT = "IMPORT_BAD_FORMAT"
    IMPORT_TOO_LARGE = "IMPORT_TOO_LARGE"
    IMPORT_NO_GPS_COLUMN = "IMPORT_NO_GPS_COLUMN"

    # 5xx — система
    GEO_CACHE_EMPTY = "GEO_CACHE_EMPTY"
    DB_UNAVAILABLE = "DB_UNAVAILABLE"
    EXTERNAL_API_FAILED = "EXTERNAL_API_FAILED"
    INTERNAL = "INTERNAL"


def register_error_handlers(app):
    """Подключает обработчики к FastAPI. Вызывается в main.py."""

    @app.exception_handler(APIError)
    async def handle_api_error(_request: Request, exc: APIError):
        log.warning(
            "API error: %s — %s",
            exc.error_code, exc.message,
            extra={"error_code": exc.error_code, "status": exc.status_code},
        )
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "ok": False,
                "error_code": exc.error_code,
                "message": exc.message,
                "details": exc.details,
            },
        )

    @app.exception_handler(HTTPException)
    async def handle_http_exception(_request: Request, exc: HTTPException):
        """Конвертирует обычные HTTPException (например 404) в единый формат."""
        code_map = {
            400: ErrorCodes.INVALID_INPUT,
            404: ErrorCodes.NOT_FOUND,
            422: ErrorCodes.VALIDATION_FAILED,
            500: ErrorCodes.INTERNAL,
            503: ErrorCodes.DB_UNAVAILABLE,
        }
        error_code = code_map.get(exc.status_code, "HTTP_" + str(exc.status_code))
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "ok": False,
                "error_code": error_code,
                "message": str(exc.detail),
            },
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_request: Request, exc: RequestValidationError):
        """Pydantic-валидация — превращаем длинный список в краткое сообщение."""
        errors = exc.errors()
        first = errors[0] if errors else {}
        loc = ".".join(str(p) for p in first.get("loc", [])[1:])  # пропускаем "body"/"query"
        msg = first.get("msg", "Невалидные данные")
        full_message = f"Поле '{loc}': {msg}" if loc else msg
        log.warning("Validation failed: %s", full_message)
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={
                "ok": False,
                "error_code": ErrorCodes.VALIDATION_FAILED,
                "message": full_message,
                "details": {"errors": errors[:5]},  # первые 5 для отладки
            },
        )

    @app.exception_handler(Exception)
    async def handle_unexpected(_request: Request, exc: Exception):
        """Любая необработанная ошибка → 500 с error_code=INTERNAL.
        В логи попадает traceback, юзер видит только общее сообщение."""
        log.error("Unhandled exception: %s", exc, exc_info=True)
        return JSONResponse(
            status_code=500,
            content={
                "ok": False,
                "error_code": ErrorCodes.INTERNAL,
                "message": "Внутренняя ошибка сервера. Подробности в логах.",
            },
        )
