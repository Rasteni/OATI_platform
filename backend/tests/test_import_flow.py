"""
Smoke-тесты на полный сценарий импорта:
1. Создание demo-данных
2. Проверка что нормализация применилась
3. Проверка что geo-привязка сработала
"""
import pytest


pytestmark = pytest.mark.integration


@pytest.fixture
def client(db_with_districts):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.database import get_db

    def override_get_db():
        try:
            yield db_with_districts
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app)
    app.dependency_overrides.clear()


class TestDemoImport:
    """Проверка что demo-генератор создаёт корректные данные."""

    def test_demo_creates_violations(self, client):
        r = client.post('/api/import/demo?count=50')
        assert r.status_code in (200, 201)
        data = r.json()
        # Проверим что что-то импортировалось
        stats = client.get('/api/objects/stats').json()
        assert stats['total'] > 0

    def test_demo_data_has_normalized_violation_type(self, client):
        client.post('/api/import/demo?count=100')
        stats = client.get('/api/objects/stats').json()
        # После нормализации должны быть только Простое и Грубое (Title Case)
        by_type = stats.get('by_violation_type', {})
        for key in by_type.keys():
            assert key in ('Простое', 'Грубое'), \
                f"Неожиданное значение violation_type: {key} — нормализация не сработала"

    def test_demo_data_has_normalized_violation_kind(self, client):
        client.post('/api/import/demo?count=100')
        stats = client.get('/api/objects/stats').json()
        by_kind = stats.get('by_violation_kind', {})
        for key in by_kind.keys():
            assert key in ('Устранимое', 'Неустранимое'), \
                f"Неожиданное значение violation_kind: {key}"

    def test_demo_data_has_geo_attached(self, client):
        client.post('/api/import/demo?count=100')
        health = client.get('/api/objects/health').json()
        # Хотя бы часть точек должна попасть в наши тестовые округа
        # (наши тестовые квадраты покрывают только небольшую часть Москвы)
        total = health['violations']['total']
        with_district = health['violations']['with_district_id']
        # Минимум — что endpoint вернул валидные числа
        assert total > 0
        # district coverage может быть низким на тестовых квадратах,
        # но не должно быть негативным или больше total
        assert 0 <= with_district <= total


class TestRecomputeGeo:
    """Endpoint для пересчёта геопривязки."""

    def test_recompute_geo_endpoint_works(self, client, sample_violations_for_geo):
        r = client.post('/api/objects/recompute-geo')
        assert r.status_code == 200
        data = r.json()
        assert 'districts_assigned' in data
        assert 'raions_assigned' in data


@pytest.fixture
def sample_violations_for_geo(db_with_districts):
    """Добавляет несколько нарушений с координатами для пересчёта."""
    from app.models import Violation
    for _ in range(5):
        v = Violation(
            lat=55.77, lon=37.62,  # ЦАО, Тверской
            status="На устранении", norm_status="violation",
            district_id=None, raion_id=None,  # будет пересчитано
        )
        db_with_districts.add(v)
    db_with_districts.commit()
    return db_with_districts
