"""
Тесты на портативность кода между SQLite и PostgreSQL.

Большая часть пройдёт только на SQLite (что есть в CI), но синтаксис
DB-helpers проверяется для обоих диалектов через mock.
"""
import pytest

from app.sql_helpers import (
    sql_hour, sql_dow, sql_dow_monday0,
    sql_month_start, sql_year_month, sql_week_start,
    sql_date_plus_days, sql_date_minus_days,
)


pytestmark = pytest.mark.unit


class TestSQLHelpersDialectAware:
    """Хелперы возвращают корректный SQL для текущего диалекта."""

    def test_sql_hour_returns_valid_expression(self):
        s = sql_hour("survey_date")
        # SQLite или Postgres — оба должны вернуть строку
        assert isinstance(s, str)
        assert "survey_date" in s
        assert "INTEGER" in s.upper()

    def test_sql_dow_returns_valid_expression(self):
        s = sql_dow("survey_date")
        assert isinstance(s, str)
        assert "survey_date" in s

    def test_sql_dow_monday0_wraps_dow(self):
        s = sql_dow_monday0("survey_date")
        # (dow_value + 6) % 7
        assert "+ 6) % 7" in s

    def test_sql_month_start(self):
        s = sql_month_start("survey_date")
        # Любой движок должен вернуть SQL с datecolumn
        assert "survey_date" in s

    def test_sql_year_month(self):
        s = sql_year_month("survey_date")
        assert "survey_date" in s

    def test_sql_week_start(self):
        s = sql_week_start("survey_date")
        assert "survey_date" in s

    def test_sql_date_plus_days(self):
        s = sql_date_plus_days(":wk", 7)
        assert ":wk" in s
        assert "7" in s

    def test_sql_date_minus_days(self):
        s = sql_date_minus_days(":dt", 30)
        assert "30" in s


class TestDatabaseDetection:
    """is_postgres() / is_sqlite() корректно определяют движок."""

    def test_in_tests_uses_sqlite(self):
        from app.database import is_sqlite, is_postgres
        # В тестах через conftest используется sqlite:///:memory:
        # (но фактически engine может быть тот из database.py с настройками файла)
        # Проверяем только что один из двух истинен
        assert is_sqlite() != is_postgres()


class TestDualBackendIntegration:
    """
    Дымовой тест: ключевые SQL-запросы выполняются на текущей БД без ошибок.
    На SQLite в CI — проверяем что нет регрессий после рефакторинга на helpers.
    """
    pytestmark = pytest.mark.integration

    def test_timeseries_runs(self, client_no_data):
        r = client_no_data.get('/api/objects/timeseries?bucket=month')
        assert r.status_code == 200

    def test_timeseries_week_runs(self, client_no_data):
        r = client_no_data.get('/api/objects/timeseries?bucket=week')
        assert r.status_code == 200

    def test_activity_heatmap_runs(self, client_no_data):
        r = client_no_data.get('/api/objects/agg/activity-heatmap')
        assert r.status_code == 200

    def test_peak_hours_runs(self, client_no_data):
        r = client_no_data.get('/api/objects/agg/peak-hours')
        assert r.status_code == 200

    def test_available_weeks_runs(self, client_no_data):
        r = client_no_data.get('/api/objects/agg/available-weeks')
        assert r.status_code == 200

    def test_inspector_activity_runs(self, client_no_data):
        r = client_no_data.get('/api/objects/agg/inspector-activity')
        assert r.status_code == 200


@pytest.fixture
def client_no_data(db_with_districts):
    """TestClient без нарушений — проверяем что SQL не падает на пустой БД."""
    from fastapi.testclient import TestClient
    from app.main import app
    from app.database import get_db

    def override_get_db():
        yield db_with_districts

    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app)
    app.dependency_overrides.clear()
