"""
Тесты геопривязки: point-in-polygon, find_district_id, find_raion_id.
"""
import pytest

from app.services.geo import (
    point_in_polygon,
    find_district_id,
    find_raion_id,
    load_districts_cache,
    load_raions_cache,
)


pytestmark = pytest.mark.unit


class TestPointInPolygon:
    """Базовый алгоритм ray-casting."""

    def test_point_inside_square(self):
        # Квадрат [0,0]-[10,10]
        poly = [[0, 0], [10, 0], [10, 10], [0, 10]]
        assert point_in_polygon(5, 5, poly) is True

    def test_point_outside_square(self):
        poly = [[0, 0], [10, 0], [10, 10], [0, 10]]
        assert point_in_polygon(15, 5, poly) is False
        assert point_in_polygon(-1, 5, poly) is False
        assert point_in_polygon(5, 15, poly) is False

    def test_point_inside_triangle(self):
        poly = [[0, 0], [10, 0], [5, 10]]
        assert point_in_polygon(5, 3) if False else point_in_polygon(5, 3, poly) is True

    def test_point_in_moscow_polygon(self):
        """Реальные координаты ЦАО."""
        # Простой ЦАО bbox: lon 37.60..37.65, lat 55.74..55.77
        cao = [[37.60, 55.74], [37.60, 55.77], [37.65, 55.77], [37.65, 55.74]]
        # Точка в центре
        assert point_in_polygon(37.62, 55.755, cao) is True
        # Точка на западе Москвы (в ЗАО, не должна попасть в ЦАО)
        assert point_in_polygon(37.40, 55.75, cao) is False


class TestFindDistrictId:
    """Поиск округа по координатам через кеш."""

    def test_finds_correct_district(self, db_with_districts):
        cache = load_districts_cache(db_with_districts)
        # Точка в Центральном (lat 55.755, lon 37.62)
        assert find_district_id(55.755, 37.62, cache) == 1
        # Точка в Западном (lat 55.74, lon 37.45)
        assert find_district_id(55.74, 37.45, cache) == 2
        # Точка в Восточном (lat 55.78, lon 37.78)
        assert find_district_id(55.78, 37.78, cache) == 3

    def test_returns_none_for_outside_moscow(self, db_with_districts):
        cache = load_districts_cache(db_with_districts)
        # Точка в Питере
        assert find_district_id(59.93, 30.31, cache) is None

    def test_returns_none_for_none_coords(self, db_with_districts):
        cache = load_districts_cache(db_with_districts)
        assert find_district_id(None, 37.62, cache) is None
        assert find_district_id(55.75, None, cache) is None

    def test_returns_none_for_empty_cache(self):
        assert find_district_id(55.75, 37.62, []) is None


class TestFindRaionId:
    """Поиск района: тестируем что works с district_id hint."""

    def test_finds_raion_with_district_hint(self, db_with_districts):
        raions_cache = load_raions_cache(db_with_districts)
        # Точка в Тверском (district=1, raion=1) — lat 55.77, lon 37.62
        result = find_raion_id(55.77, 37.62, raions_cache, district_id=1)
        assert result == 1

    def test_finds_raion_without_hint(self, db_with_districts):
        raions_cache = load_raions_cache(db_with_districts)
        # Без hint должен всё равно найти
        result = find_raion_id(55.74, 37.40, raions_cache)
        assert result == 3  # Кунцево

    def test_returns_none_outside_any_raion(self, db_with_districts):
        raions_cache = load_raions_cache(db_with_districts)
        # Точка где-то в Подмосковье
        assert find_raion_id(56.0, 38.0, raions_cache) is None
