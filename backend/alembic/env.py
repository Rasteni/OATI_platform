"""
Alembic environment.

Подхватывает DATABASE_URL из app.config — миграции работают на той же БД
что и приложение (SQLite или PostgreSQL).
"""
from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

from alembic import context

# Подключаем metadata из приложения чтобы --autogenerate работал
from app.config import get_settings
from app.database import Base
# Импортируем все модели чтобы Base.metadata знал о них
from app.models import District, Raion, Violation  # noqa: F401

# Alembic Config object
config = context.config

# Подгружаем URL из app.config (а не из alembic.ini)
settings = get_settings()
config.set_main_option("sqlalchemy.url", settings.DATABASE_URL)

# Настройка логирования
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# MetaData для --autogenerate
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Offline-режим: генерирует SQL-скрипт без подключения к БД."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=url.startswith("sqlite"),  # SQLite не умеет ALTER COLUMN
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Online-режим: применяет миграции к работающей БД."""
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = config.get_main_option("sqlalchemy.url")

    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        is_sqlite = connection.engine.dialect.name == "sqlite"
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            # SQLite не поддерживает большинство ALTER операций —
            # batch_mode даёт workaround через temp table
            render_as_batch=is_sqlite,
            compare_type=True,
            compare_server_default=True,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
