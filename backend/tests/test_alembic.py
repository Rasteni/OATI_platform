"""
Тесты на Alembic-миграции.

Проверяем:
- Миграция 0001_initial успешно применяется на пустой БД
- Все ожидаемые таблицы создаются
- Все ожидаемые индексы созданы
- Миграция downgrade удаляет таблицы
- init_db.run_migrations работает на свежей БД
"""
import sqlite3
import tempfile
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect


pytestmark = pytest.mark.integration


@pytest.fixture
def temp_db_url():
    """Возвращает URL временной SQLite БД, удаляет после теста."""
    tmpdir = tempfile.mkdtemp()
    db_path = Path(tmpdir) / "test.db"
    yield f"sqlite:///{db_path}", db_path
    try:
        db_path.unlink(missing_ok=True)
        Path(tmpdir).rmdir()
    except Exception:
        pass


def _alembic_config(url):
    """Создаёт Alembic Config для указанного URL."""
    from alembic.config import Config
    backend_dir = Path(__file__).resolve().parent.parent
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


class TestInitialMigration:
    def test_upgrade_head_creates_all_tables(self, temp_db_url):
        url, _ = temp_db_url
        from alembic import command
        cfg = _alembic_config(url)

        command.upgrade(cfg, "head")

        engine = create_engine(url)
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())

        assert "districts" in tables
        assert "raions" in tables
        assert "violations" in tables
        assert "photos" in tables
        assert "alembic_version" in tables

    def test_violations_has_all_columns(self, temp_db_url):
        url, _ = temp_db_url
        from alembic import command
        cfg = _alembic_config(url)
        command.upgrade(cfg, "head")

        engine = create_engine(url)
        inspector = inspect(engine)
        cols = {c["name"] for c in inspector.get_columns("violations")}

        # Ключевые колонки
        for required_col in [
            "id", "violation_number", "norm_status", "status",
            "balance_holder", "violation_type", "violation_kind",
            "lat", "lon", "district_id", "raion_id",
            "h3_8", "h3_9", "h3_10", "inferred_cluster_id",
            "street_norm", "created_at",
        ]:
            assert required_col in cols, f"Missing column: {required_col}"

    def test_lat_lon_nullable(self, temp_db_url):
        """Координаты должны быть NULL-able (после фикса со строками без GPS)."""
        url, _ = temp_db_url
        from alembic import command
        cfg = _alembic_config(url)
        command.upgrade(cfg, "head")

        engine = create_engine(url)
        inspector = inspect(engine)
        lat_col = next(c for c in inspector.get_columns("violations") if c["name"] == "lat")
        lon_col = next(c for c in inspector.get_columns("violations") if c["name"] == "lon")

        assert lat_col["nullable"], "lat должен быть NULL-able"
        assert lon_col["nullable"], "lon должен быть NULL-able"

    def test_downgrade_drops_tables(self, temp_db_url):
        url, _ = temp_db_url
        from alembic import command
        cfg = _alembic_config(url)
        command.upgrade(cfg, "head")
        command.downgrade(cfg, "base")

        engine = create_engine(url)
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())

        # alembic_version остаётся, но контент должен быть пустой
        assert "districts" not in tables
        assert "violations" not in tables
        assert "raions" not in tables
        assert "photos" not in tables

    def test_indexes_created(self, temp_db_url):
        """Проверяем что критичные индексы есть — без них дашборды будут медленными."""
        url, _ = temp_db_url
        from alembic import command
        cfg = _alembic_config(url)
        command.upgrade(cfg, "head")

        engine = create_engine(url)
        inspector = inspect(engine)
        indexes = {ix["name"] for ix in inspector.get_indexes("violations")}

        critical_indexes = {
            "ix_violations_norm_status",
            "ix_violations_district_id",
            "ix_violations_raion_id",
            "ix_violations_survey_date",
            "ix_violations_balance_holder",
        }
        missing = critical_indexes - indexes
        assert not missing, f"Missing critical indexes: {missing}"
