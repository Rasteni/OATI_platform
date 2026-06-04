"""
Конфигурация приложения.

Поддерживает две БД:
- PostgreSQL (production) — задаётся переменной DATABASE_URL=postgresql+psycopg://...
- SQLite (dev / бесплатный хостинг) — fallback если DATABASE_URL не задан

PostGIS используется автоматически если БД его поддерживает (Postgres + расширение postgis).
"""
import os
from functools import lru_cache
from pathlib import Path


class Settings:
    _explicit_url = os.getenv("DATABASE_URL", "").strip()
    DB_PATH: str = os.getenv("DB_PATH", str(Path(__file__).resolve().parent.parent.parent / "oati.db"))

    @property
    def DATABASE_URL(self) -> str:
        if self._explicit_url:
            # Render.com даёт URL вида postgres://, нужен postgresql+psycopg://
            url = self._explicit_url
            if url.startswith("postgres://"):
                url = url.replace("postgres://", "postgresql+psycopg://", 1)
            elif url.startswith("postgresql://") and "+psycopg" not in url:
                url = url.replace("postgresql://", "postgresql+psycopg://", 1)
            return url
        return f"sqlite:///{self.DB_PATH}"

    @property
    def IS_POSTGRES(self) -> bool:
        return self.DATABASE_URL.startswith("postgresql")

    @property
    def IS_SQLITE(self) -> bool:
        return self.DATABASE_URL.startswith("sqlite")

    CORS_ORIGINS: list[str] = ["*"]
    APP_NAME: str = "ОАТИ · Геоаналитика"
    MAX_UPLOAD_MB: int = 50

    # Pool настройки — нужны только для Postgres, SQLite их игнорирует
    DB_POOL_SIZE: int = int(os.getenv("DB_POOL_SIZE", "5"))
    DB_POOL_MAX_OVERFLOW: int = int(os.getenv("DB_POOL_MAX_OVERFLOW", "10"))


@lru_cache
def get_settings() -> Settings:
    return Settings()
