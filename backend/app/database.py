"""
Подключение к БД с поддержкой SQLite и PostgreSQL.

SQLite: для разработки и бесплатного хостинга
PostgreSQL: для продакшна с persistence, concurrency, и опциональным PostGIS

Выбор движка делается через DATABASE_URL — см. config.py.
"""
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import get_settings
from app.core.logging import get_logger

log = get_logger(__name__)
settings = get_settings()


def _make_engine() -> Engine:
    """
    Создаёт engine с настройками под конкретный движок БД.
    SQLite требует особый connect_args, Postgres — pool settings.
    """
    if settings.IS_SQLITE:
        engine = create_engine(
            settings.DATABASE_URL,
            connect_args={"check_same_thread": False},
            pool_pre_ping=True,
        )
        # Включаем foreign keys в SQLite (по умолчанию выключены)
        @event.listens_for(engine, "connect")
        def set_sqlite_pragma(dbapi_connection, _):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            # WAL mode — параллельное чтение во время записи
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.close()
        log.info("Connected to SQLite at %s", settings.DB_PATH)
    elif settings.IS_POSTGRES:
        engine = create_engine(
            settings.DATABASE_URL,
            pool_size=settings.DB_POOL_SIZE,
            max_overflow=settings.DB_POOL_MAX_OVERFLOW,
            pool_pre_ping=True,
            pool_recycle=3600,  # переиспользовать соединения раз в час
        )
        # Логируем без credentials
        safe_url = settings.DATABASE_URL.split("@")[-1] if "@" in settings.DATABASE_URL else settings.DATABASE_URL
        log.info("Connected to PostgreSQL at %s", safe_url)
    else:
        raise RuntimeError(f"Unsupported database: {settings.DATABASE_URL}")
    return engine


engine = _make_engine()

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def is_postgres() -> bool:
    """Удобный хелпер для DB-aware кода (date functions, JSON columns)."""
    return engine.dialect.name == "postgresql"


def is_sqlite() -> bool:
    return engine.dialect.name == "sqlite"
