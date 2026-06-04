"""
Middleware для логирования каждого запроса.

На каждый запрос пишется:
- начало (DEBUG)
- результат с duration_ms (INFO для 2xx, WARNING для 4xx, ERROR для 5xx)
- request_id в ContextVar — все логи из обработчика связаны с этим request_id
"""
import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.core.logging import get_logger, request_id_ctx

log = get_logger("api.request")


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    """
    Логирует каждый HTTP-запрос с измерением времени.
    Проставляет request_id (UUID4 первые 8 символов) в ContextVar
    для трассировки в логах внутренних модулей.
    """

    # Пути которые логируются на DEBUG уровне (фоновый шум — статика, favicon)
    QUIET_PATHS = {
        "/styles.css", "/app.js", "/favicon.ico",
    }

    async def dispatch(self, request: Request, call_next):
        # Генерируем короткий ID запроса для трассировки
        rid = uuid.uuid4().hex[:8]
        request_id_ctx.set(rid)

        path = request.url.path
        method = request.method
        quiet = path in self.QUIET_PATHS or path.startswith("/static/")

        if not quiet:
            log.debug("→ %s %s", method, path, extra={"method": method, "path": path})

        start = time.perf_counter()
        try:
            response: Response = await call_next(request)
            duration_ms = round((time.perf_counter() - start) * 1000, 1)

            status_code = response.status_code
            if quiet:
                # Статика: только если ошибка
                if status_code >= 400:
                    log.warning(
                        "← %s %s → %d", method, path, status_code,
                        extra={"method": method, "path": path,
                               "status": status_code, "duration_ms": duration_ms},
                    )
            else:
                level = "info" if status_code < 400 else ("warning" if status_code < 500 else "error")
                getattr(log, level)(
                    "← %s %s → %d (%sms)", method, path, status_code, duration_ms,
                    extra={"method": method, "path": path,
                           "status": status_code, "duration_ms": duration_ms},
                )
            # Возвращаем request_id в заголовке для отладки
            response.headers["X-Request-ID"] = rid
            return response
        except Exception:
            duration_ms = round((time.perf_counter() - start) * 1000, 1)
            log.exception(
                "✗ %s %s → exception (%sms)", method, path, duration_ms,
                extra={"method": method, "path": path, "duration_ms": duration_ms},
            )
            raise
        finally:
            request_id_ctx.set(None)
