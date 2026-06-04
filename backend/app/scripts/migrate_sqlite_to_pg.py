"""
CLI: миграция данных из SQLite в PostgreSQL.

Использование:
    python -m app.scripts.migrate_sqlite_to_pg \
        --source /app/data/oati.db \
        --target "postgresql://user:pwd@host:5432/db" \
        [--batch 1000] [--skip-tables photos]

Что делает:
1. Подключается к обеим БД
2. Прогоняет миграции на target (PostgreSQL) — создаёт схему
3. Копирует данные по таблицам в правильном порядке (с учётом FK)
4. Сохраняет ID — important чтобы FK не сломались
5. Для PostgreSQL обновляет sequence'ы после копирования

Безопасно для повторного запуска: использует INSERT ... ON CONFLICT DO NOTHING
если PostgreSQL, или проверку существования для SQLite.

Не копирует:
- photos по умолчанию (большие файлы — копируются отдельно через rsync)
- alembic_version — создаётся миграциями

Что нужно сделать ДО запуска:
1. Создать пустую PostgreSQL БД (postgres супер-пользователь):
     CREATE DATABASE oati;
2. Сохранить SQLite (cp на всякий случай)
3. Запустить миграцию
4. После проверки можно удалить SQLite
"""
import argparse
import logging
import sys
from pathlib import Path

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

# Чтобы запускать из проекта
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

log = logging.getLogger(__name__)


# Таблицы в порядке копирования (FK учтены)
TABLES_IN_ORDER = [
    "districts",   # независимая
    "raions",      # ссылается на districts
    "violations",  # ссылается на districts и raions
    "photos",      # ссылается на violations
]


def normalize_pg_url(url: str) -> str:
    """Конвертирует postgres:// → postgresql+psycopg:// для современного драйвера."""
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg://", 1)
    if url.startswith("postgresql://") and "+psycopg" not in url:
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


def apply_migrations(target_url: str):
    """Создаёт схему в target через alembic upgrade head."""
    from alembic import command
    from alembic.config import Config

    backend_dir = Path(__file__).resolve().parent.parent.parent
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", target_url)
    log.info("Applying migrations to target...")
    command.upgrade(cfg, "head")
    log.info("Schema ready in target")


def copy_table(src_session, dst_session, table_name: str, batch_size: int = 1000) -> int:
    """
    Копирует все строки из src в dst для одной таблицы.
    Возвращает количество скопированных строк.
    Использует SQLAlchemy Core для скорости и совместимости.
    """
    # Получаем структуру таблицы из source
    src_engine = src_session.get_bind()
    dst_engine = dst_session.get_bind()
    src_inspector = inspect(src_engine)

    if table_name not in src_inspector.get_table_names():
        log.warning("Table %s not in source, skipping", table_name)
        return 0

    columns = [c["name"] for c in src_inspector.get_columns(table_name)]
    cols_sql = ", ".join(columns)

    # Берём по batches чтобы не съесть память
    total = src_session.execute(text(f"SELECT COUNT(*) FROM {table_name}")).scalar() or 0
    if total == 0:
        log.info("  %s: empty, skip", table_name)
        return 0

    log.info("  %s: %d rows", table_name, total)

    offset = 0
    copied = 0
    while True:
        rows = src_session.execute(
            text(f"SELECT {cols_sql} FROM {table_name} ORDER BY id LIMIT :lim OFFSET :off"),
            {"lim": batch_size, "off": offset},
        ).all()
        if not rows:
            break

        # Готовим INSERT
        placeholders = ", ".join(f":{c}" for c in columns)
        is_postgres = dst_engine.dialect.name == "postgresql"
        if is_postgres:
            insert_sql = f"INSERT INTO {table_name} ({cols_sql}) VALUES ({placeholders}) ON CONFLICT DO NOTHING"
        else:
            insert_sql = f"INSERT OR IGNORE INTO {table_name} ({cols_sql}) VALUES ({placeholders})"

        for row in rows:
            row_dict = dict(zip(columns, row))
            dst_session.execute(text(insert_sql), row_dict)

        dst_session.commit()
        copied += len(rows)
        offset += batch_size

        # Прогресс
        if copied % (batch_size * 10) == 0 or copied >= total:
            log.info("    %d / %d (%.0f%%)", copied, total, copied / total * 100)

    return copied


def fix_postgres_sequences(dst_session, table_name: str):
    """
    После INSERT с явными ID нужно обновить SERIAL/IDENTITY sequence,
    иначе следующий INSERT без ID получит конфликт по primary key.
    """
    # Для каждой PK-колонки типа integer
    inspector = inspect(dst_session.get_bind())
    pks = inspector.get_pk_constraint(table_name)["constrained_columns"]
    for pk in pks:
        # Имя sequence по-умолчанию: <table>_<col>_seq
        sql = text(f"""
            SELECT setval(
                pg_get_serial_sequence('{table_name}', '{pk}'),
                COALESCE((SELECT MAX({pk}) FROM {table_name}), 1),
                true
            )
        """)
        try:
            dst_session.execute(sql)
            dst_session.commit()
        except Exception as e:
            log.warning("Could not fix sequence for %s.%s: %s", table_name, pk, e)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", required=True, help="Path to SQLite file (например /app/data/oati.db)")
    parser.add_argument("--target", required=True, help="PostgreSQL URL (postgresql://...)")
    parser.add_argument("--batch", type=int, default=1000, help="Размер батча для копирования")
    parser.add_argument("--skip-tables", default="", help="Таблицы которые пропустить, через запятую")
    parser.add_argument("--dry-run", action="store_true", help="Только показать что будет скопировано")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    source_path = Path(args.source)
    if not source_path.exists():
        log.error("Source SQLite not found: %s", source_path)
        sys.exit(1)

    src_url = f"sqlite:///{source_path.absolute()}"
    dst_url = normalize_pg_url(args.target)
    skip = {t.strip() for t in args.skip_tables.split(",") if t.strip()}

    log.info("Source: %s", src_url)
    log.info("Target: %s", dst_url.split("@")[-1] if "@" in dst_url else dst_url)

    src_engine = create_engine(src_url)
    dst_engine = create_engine(dst_url)

    # 1. Применяем миграции на target
    log.info("=" * 60)
    log.info("Step 1: applying migrations to target")
    apply_migrations(dst_url)

    # 2. Копируем данные
    log.info("=" * 60)
    log.info("Step 2: copying data")

    SrcSession = sessionmaker(bind=src_engine)
    DstSession = sessionmaker(bind=dst_engine)
    src_session = SrcSession()
    dst_session = DstSession()

    try:
        total = 0
        for table in TABLES_IN_ORDER:
            if table in skip:
                log.info("  %s: skipped (--skip-tables)", table)
                continue
            if args.dry_run:
                cnt = src_session.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar() or 0
                log.info("  %s: would copy %d rows", table, cnt)
                total += cnt
                continue
            copied = copy_table(src_session, dst_session, table, args.batch)
            total += copied

        # 3. Обновляем sequences для PostgreSQL
        if not args.dry_run and dst_engine.dialect.name == "postgresql":
            log.info("=" * 60)
            log.info("Step 3: fixing PostgreSQL sequences")
            for table in TABLES_IN_ORDER:
                if table not in skip:
                    fix_postgres_sequences(dst_session, table)
                    log.info("  %s: sequence updated", table)

        log.info("=" * 60)
        if args.dry_run:
            log.info("DRY RUN: would copy %d rows total", total)
        else:
            log.info("SUCCESS: copied %d rows total", total)
            log.info("Verify: run application with DATABASE_URL=%s and check /api/objects/health",
                     dst_url.split("@")[-1] if "@" in dst_url else dst_url)
    finally:
        src_session.close()
        dst_session.close()


if __name__ == "__main__":
    main()
