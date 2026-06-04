"""
Централизованная настройка логирования.

Один формат на все приложение, легко переключается между:
- dev (human-readable, цветной)
- prod (JSON, для агрегации в Loki/Sentry/CloudWatch)

Уровень управляется через env var LOG_LEVEL (default: INFO).
Формат через env var LOG_FORMAT (default: text, можно json).
"""
import json
import logging
import logging.config
import os
import sys
import time
import traceback
from contextvars import ContextVar
from datetime import datetime
from typing import Any


# ContextVar для request_id — позволяет связать все логи одного запроса
request_id_ctx: ContextVar[str | None] = ContextVar("request_id", default=None)


class JSONFormatter(logging.Formatter):
    """Форматтер для production — выводит структурированный JSON."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.utcnow().isoformat() + "Z",
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        # Добавляем request_id если есть в контексте
        rid = request_id_ctx.get()
        if rid:
            payload["request_id"] = rid
        # Добавляем кастомные поля если переданы через extra={"key": "val"}
        for key in ("path", "method", "status", "duration_ms", "error_code", "violation_id"):
            val = getattr(record, key, None)
            if val is not None:
                payload[key] = val
        # Traceback при ошибке
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


class HumanFormatter(logging.Formatter):
    """Форматтер для dev — компактный, читабельный, с цветом."""

    COLORS = {
        "DEBUG": "\033[90m",     # серый
        "INFO": "\033[36m",      # циан
        "WARNING": "\033[33m",   # жёлтый
        "ERROR": "\033[31m",     # красный
        "CRITICAL": "\033[35m",  # пурпурный
    }
    RESET = "\033[0m"
    BOLD = "\033[1m"

    def format(self, record: logging.LogRecord) -> str:
        color = self.COLORS.get(record.levelname, "")
        ts = datetime.utcnow().strftime("%H:%M:%S.%f")[:-3]
        # Сокращаем имя логгера до 24 символов
        name = record.name
        if len(name) > 24:
            parts = name.split(".")
            name = ".".join(p[:3] for p in parts[:-1]) + "." + parts[-1]
            name = name[:24]

        msg = record.getMessage()
        rid = request_id_ctx.get()
        rid_str = f" [{rid[:8]}]" if rid else ""

        # Кастомные поля
        extras = []
        for key in ("path", "method", "status", "duration_ms", "error_code"):
            val = getattr(record, key, None)
            if val is not None:
                extras.append(f"{key}={val}")
        extras_str = " " + " ".join(extras) if extras else ""

        result = f"{color}{ts} {record.levelname:7s}{self.RESET} {self.BOLD}{name:24s}{self.RESET}{rid_str} {msg}{extras_str}"
        if record.exc_info:
            result += "\n" + self.formatException(record.exc_info)
        return result


def setup_logging():
    """Вызывается при старте приложения. Настраивает root logger и подавляет шум."""
    level = os.environ.get("LOG_LEVEL", "INFO").upper()
    fmt = os.environ.get("LOG_FORMAT", "text").lower()

    handler = logging.StreamHandler(sys.stdout)
    if fmt == "json":
        handler.setFormatter(JSONFormatter())
    else:
        handler.setFormatter(HumanFormatter())

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)

    # Подавляем шум от сторонних библиотек
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("multipart").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    """Удобный helper. Принято использовать get_logger(__name__) в каждом модуле."""
    return logging.getLogger(name)
