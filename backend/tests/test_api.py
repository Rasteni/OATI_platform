"""
Тесты API endpoints через FastAPI TestClient.
Поднимаем приложение с тестовой БД, дёргаем endpoints, проверяем ответы.
"""
from datetime import date, datetime, timedelta
import pytest

from fastapi.testclient import TestClient


pytestmark = pytest.mark.integration


@pytest.fixture
def client(db_with_districts):
    """
    TestClient с переопределённой БД-зависимостью.
    Все запросы пойдут в тестовую in-memory БД с тремя округами.
    """
    from app.main import app
    from app.database import get_db

    def override_get_db():
        try:
            yield db_with_districts
        finally:
            pass  # БД закроется в фикстуре

    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def sample_violations(db_with_districts):
    """Добавляет 10 тестовых нарушений с разными свойствами."""
    from app.models import Violation
    base_date = date(2026, 5, 1)
    survey_dt = datetime(2026, 5, 15, 10, 0)

    violations = [
        # 5 нарушений в Тверском районе (ЦАО)
        Violation(
            lat=55.77, lon=37.62, district_id=1, raion_id=1,
            status="На устранении", norm_status="violation",
            balance_holder='ГБУ "Жилищник района Тверской"',
            responsible_person='Иванов И.И.',
            violation_type='Простое', violation_kind='Устранимое',
            survey_date=survey_dt,
            fix_deadline=base_date + timedelta(days=10),
            violation_name_ekn='Не убран дорожный знак',
            department='ОАТИ по ЦАО',
        ),
        Violation(
            lat=55.77, lon=37.62, district_id=1, raion_id=1,
            status="Снято с контроля", norm_status="closed",
            balance_holder='ГБУ "Жилищник района Тверской"',
            responsible_person='Иванов И.И.',
            violation_type='Грубое', violation_kind='Устранимое',
            survey_date=survey_dt,
            violation_name_ekn='Не убран дорожный знак',
            department='ОАТИ по ЦАО',
        ),
        Violation(
            lat=55.77, lon=37.62, district_id=1, raion_id=1,
            status="Критическое", norm_status="critical",
            balance_holder='ГБУ "Жилищник района Тверской"',
            criticality='Да',
            violation_type='Грубое', violation_kind='Неустранимое',
            survey_date=survey_dt,
            department='ОАТИ по ЦАО',
        ),
        Violation(
            lat=55.77, lon=37.62, district_id=1, raion_id=1,
            status="На устранении", norm_status="violation",
            fix_deadline=date(2025, 1, 1),  # просрочено
            survey_date=survey_dt,
            department='ОАТИ по ЦАО',
        ),
        Violation(
            lat=55.77, lon=37.62, district_id=1, raion_id=1,
            status="Снято с контроля", norm_status="closed",
            survey_date=survey_dt,
            department='ОАТИ по ЦАО',
        ),
        # 3 в Кунцево (ЗАО)
        Violation(
            lat=55.74, lon=37.40, district_id=2, raion_id=3,
            status="На устранении", norm_status="violation",
            balance_holder='ГБУ "Жилищник района Кунцево"',
            violation_type='Простое', violation_kind='Устранимое',
            survey_date=survey_dt,
            department='ОАТИ по ЗАО',
        ),
        Violation(
            lat=55.74, lon=37.40, district_id=2, raion_id=3,
            status="Снято с контроля", norm_status="closed",
            balance_holder='ГБУ "Жилищник района Кунцево"',
            violation_type='Простое',
            survey_date=survey_dt,
            department='ОАТИ по ЗАО',
        ),
        Violation(
            lat=55.74, lon=37.40, district_id=2, raion_id=3,
            status="Снято с контроля", norm_status="closed",
            survey_date=survey_dt,
        ),
        # 2 без координат (district_id=None) — проверка что считаются в общую статистику
        Violation(
            lat=None, lon=None, district_id=None, raion_id=None,
            status="На устранении", norm_status="violation",
            survey_date=survey_dt,
        ),
        Violation(
            lat=None, lon=None, district_id=None, raion_id=None,
            status="Снято с контроля", norm_status="closed",
        ),
    ]
    for v in violations:
        db_with_districts.add(v)
    db_with_districts.commit()
    return db_with_districts


# ════════════════════════════════════════════════════════════════
# /api/objects/stats — главный endpoint статистики
# ════════════════════════════════════════════════════════════════
class TestStatsEndpoint:
    def test_empty_db_returns_zeros(self, client):
        r = client.get('/api/objects/stats')
        assert r.status_code == 200
        data = r.json()
        assert data['total'] == 0
        assert data['by_status'] == {}

    def test_total_includes_all_violations(self, client, sample_violations):
        """Total должен включать ВСЕ нарушения, включая без координат."""
        r = client.get('/api/objects/stats')
        assert r.status_code == 200
        data = r.json()
        assert data['total'] == 10  # 5+3+2

    def test_by_status_breakdown(self, client, sample_violations):
        r = client.get('/api/objects/stats')
        data = r.json()
        by_status = data['by_status']
        assert by_status.get('violation', 0) == 4  # 2 в Тверском + 1 в Кунцево + 1 без коорд
        assert by_status.get('closed', 0) == 5   # 2 Тверской + 2 Кунцево + 1 без коорд
        assert by_status.get('critical', 0) == 1  # 1 в Тверском

    def test_overdue_count(self, client, sample_violations):
        """Просроченные считаются по fix_deadline < today И не закрытые."""
        r = client.get('/api/objects/stats')
        data = r.json()
        assert data['overdue_count'] == 1  # одно с deadline 2025-01-01

    def test_by_violation_type_breakdown(self, client, sample_violations):
        """Новое поле by_violation_type."""
        r = client.get('/api/objects/stats')
        data = r.json()
        assert 'by_violation_type' in data
        by_type = data['by_violation_type']
        assert by_type.get('Простое', 0) == 3
        assert by_type.get('Грубое', 0) == 2

    def test_by_violation_kind_breakdown(self, client, sample_violations):
        """Новое поле by_violation_kind."""
        r = client.get('/api/objects/stats')
        data = r.json()
        assert 'by_violation_kind' in data
        by_kind = data['by_violation_kind']
        assert by_kind.get('Устранимое', 0) == 3
        assert by_kind.get('Неустранимое', 0) == 1

    def test_cross_by_district_type(self, client, sample_violations):
        """Кросс-табуляция округ × тип."""
        r = client.get('/api/objects/stats')
        data = r.json()
        assert 'cross_by_district_type' in data
        cross = data['cross_by_district_type']
        # ЦАО: 1 Простое + 1 Грубое (без critical потому что у того violation_type не Грубое)
        # На самом деле — у одного из ЦАО violation_type='Грубое' (нарушение #3 critical),
        # у нарушения #1 — 'Простое', у #2 — 'Грубое'
        assert 'ЦАО' in cross
        assert cross['ЦАО'].get('Простое', 0) == 1
        assert cross['ЦАО'].get('Грубое', 0) == 2  # 2 шт. с типом 'Грубое'
        # ЗАО: 2 простых
        assert cross['ЗАО'].get('Простое', 0) == 2


# ════════════════════════════════════════════════════════════════
# /api/objects/health — диагностика
# ════════════════════════════════════════════════════════════════
class TestHealthEndpoint:
    def test_empty_db(self, client):
        r = client.get('/api/objects/health')
        assert r.status_code == 200
        data = r.json()
        assert data['violations']['total'] == 0
        assert data['geo_dictionaries']['districts_in_db'] == 3
        assert data['geo_dictionaries']['raions_in_db'] == 4

    def test_with_violations(self, client, sample_violations):
        r = client.get('/api/objects/health')
        data = r.json()
        v = data['violations']
        assert v['total'] == 10
        assert v['with_district_id'] == 8   # 5 ЦАО + 3 ЗАО
        assert v['with_raion_id'] == 8       # та же логика
        # 2 без координат и district_id

    def test_coverage_percentages(self, client, sample_violations):
        r = client.get('/api/objects/health')
        data = r.json()
        assert data['diagnostics']['district_coverage_pct'] == 80.0   # 8 из 10
        assert data['diagnostics']['raion_coverage_pct'] == 80.0


# ════════════════════════════════════════════════════════════════
# /api/objects/agg/data-quality — новый виджет
# ════════════════════════════════════════════════════════════════
class TestDataQualityEndpoint:
    def test_empty_db(self, client):
        r = client.get('/api/objects/agg/data-quality')
        assert r.status_code == 200
        data = r.json()
        assert data['total'] == 0
        assert data['fields'] == []

    def test_returns_field_completeness(self, client, sample_violations):
        r = client.get('/api/objects/agg/data-quality')
        data = r.json()
        assert data['total'] == 10
        fields = {f['field']: f for f in data['fields']}
        # Координаты заполнены у 8 из 10
        assert fields['Координаты']['filled'] == 8
        assert fields['Координаты']['pct'] == 80.0
        # Округ привязан тоже у 8
        assert fields['Округ (привязка)']['filled'] == 8
        # Балансодержатель только у 4 нарушений
        assert fields['Балансодержатель']['filled'] == 4


# ════════════════════════════════════════════════════════════════
# /api/objects/agg/raions — топ районов
# ════════════════════════════════════════════════════════════════
class TestRaionsAggEndpoint:
    def test_groups_by_raion_id(self, client, sample_violations):
        r = client.get('/api/objects/agg/raions')
        assert r.status_code == 200
        data = r.json()
        items = data['items']
        # 2 района с нарушениями: Тверской (5) и Кунцево (3)
        names = [i['name'] for i in items]
        assert 'Тверской' in names
        assert 'Кунцево' in names

    def test_sorted_by_total_desc(self, client, sample_violations):
        r = client.get('/api/objects/agg/raions')
        items = r.json()['items']
        # Тверской должен идти первым — у него 5 нарушений
        assert items[0]['name'] == 'Тверской'
        assert items[0]['total'] == 5
        assert items[1]['name'] == 'Кунцево'
        assert items[1]['total'] == 3

    def test_includes_district_code(self, client, sample_violations):
        r = client.get('/api/objects/agg/raions')
        items = r.json()['items']
        tverskoy = next(i for i in items if i['name'] == 'Тверской')
        assert tverskoy['district_code'] == 'ЦАО'


# ════════════════════════════════════════════════════════════════
# /api/objects/agg/peak-hours
# ════════════════════════════════════════════════════════════════
class TestPeakHoursEndpoint:
    def test_returns_top_5(self, client, sample_violations):
        r = client.get('/api/objects/agg/peak-hours')
        assert r.status_code == 200
        data = r.json()
        assert 'peaks' in data
        assert len(data['peaks']) <= 5

    def test_peak_has_required_fields(self, client, sample_violations):
        r = client.get('/api/objects/agg/peak-hours')
        peaks = r.json()['peaks']
        if peaks:
            peak = peaks[0]
            assert 'hour' in peak
            assert 'dow' in peak
            assert 'dow_name' in peak
            assert 'count' in peak


# ════════════════════════════════════════════════════════════════
# /api/objects/agg/closure-velocity
# ════════════════════════════════════════════════════════════════
class TestClosureVelocityEndpoint:
    def test_returns_required_fields(self, client, sample_violations):
        r = client.get('/api/objects/agg/closure-velocity')
        assert r.status_code == 200
        data = r.json()
        for field in ['closed_last_7d', 'closed_prev_7d', 'new_last_7d', 'delta_pct', 'net']:
            assert field in data, f"Поле {field} отсутствует в ответе"
            assert isinstance(data[field], int)


# ════════════════════════════════════════════════════════════════
# /api/objects/timeseries — динамика
# ════════════════════════════════════════════════════════════════
class TestTimeseriesEndpoint:
    def test_default_month_bucket(self, client, sample_violations):
        r = client.get('/api/objects/timeseries')
        assert r.status_code == 200
        data = r.json()
        assert data['bucket'] == 'month'
        assert isinstance(data['data'], list)

    def test_week_bucket(self, client, sample_violations):
        r = client.get('/api/objects/timeseries?bucket=week')
        assert r.status_code == 200
        assert r.json()['bucket'] == 'week'

    def test_invalid_bucket_rejected(self, client):
        r = client.get('/api/objects/timeseries?bucket=invalid')
        assert r.status_code == 422  # FastAPI validation


# ════════════════════════════════════════════════════════════════
# /api/objects/agg/available-weeks
# ════════════════════════════════════════════════════════════════
class TestAvailableWeeksEndpoint:
    def test_returns_weeks(self, client, sample_violations):
        r = client.get('/api/objects/agg/available-weeks')
        assert r.status_code == 200
        data = r.json()
        assert 'weeks' in data
        # У нас все нарушения за 2026-05-15, значит одна неделя
        assert len(data['weeks']) >= 1
        if data['weeks']:
            assert 'week_start' in data['weeks'][0]
            assert 'count' in data['weeks'][0]


# ════════════════════════════════════════════════════════════════
# /api/objects/geojson — карта, фильтр строк без координат
# ════════════════════════════════════════════════════════════════
class TestGeoJSONEndpoint:
    def test_excludes_violations_without_coords(self, client, sample_violations):
        """Точки без GPS должны быть в БД (видны в /stats), но НЕ на карте."""
        # Из 10 нарушений 2 без координат
        stats = client.get('/api/objects/stats').json()
        assert stats['total'] == 10

        r = client.get('/api/objects/geojson')
        assert r.status_code == 200
        data = r.json()
        features = data.get('features', [])
        # На карте должно быть 8 — без точек без GPS
        assert len(features) == 8, \
            f"Ожидалось 8 точек с координатами, получили {len(features)}"
        # Все features должны иметь координаты
        for f in features:
            coords = f['geometry']['coordinates']
            assert coords[0] is not None
            assert coords[1] is not None
