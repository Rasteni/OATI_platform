"""
Общие фикстуры для тестов.

Создаёт изолированную in-memory SQLite БД для каждого теста,
плюс TestClient для FastAPI endpoints.
"""
import os
import sys
from pathlib import Path

import pytest

# Гарантируем что backend в PYTHONPATH
BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

# Используем in-memory БД для скорости и изоляции
os.environ.setdefault("DB_PATH", ":memory:")


@pytest.fixture(scope="function")
def db():
    """
    Изолированная in-memory SQLite БД на каждый тест.
    Создаёт схему и сидит округа из bootstrap (без обращения к OSM).
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.models import Base

    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = SessionLocal()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture(scope="function")
def db_with_districts(db):
    """БД с заполненным справочником округов и районов из кеша."""
    from app.init_db import seed_districts
    # seed_districts читает кеш из файла и не делает сетевых запросов
    # но требует чтобы переменная settings.DB_PATH совпадала с нашим engine
    # Сделаем альтернативный seed вручную для тестов
    from app.models import District, Raion
    # Полигоны в формате [[lon, lat], ...] — как в moscow_geo_cache.json и point_in_polygon
    districts = [
        District(
            id=1, code="ЦАО", name="Центральный",
            full_name="Центральный административный округ",
            center_lat=55.7558, center_lon=37.6173,
            polygon_json='[[37.60, 55.74],[37.60, 55.77],[37.65, 55.77],[37.65, 55.74]]',
        ),
        District(
            id=2, code="ЗАО", name="Западный",
            full_name="Западный административный округ",
            center_lat=55.74, center_lon=37.45,
            polygon_json='[[37.40, 55.70],[37.40, 55.78],[37.55, 55.78],[37.55, 55.70]]',
        ),
        District(
            id=3, code="ВАО", name="Восточный",
            full_name="Восточный административный округ",
            center_lat=55.78, center_lon=37.78,
            polygon_json='[[37.70, 55.75],[37.70, 55.82],[37.90, 55.82],[37.90, 55.75]]',
        ),
    ]
    raions = [
        Raion(
            id=1, district_id=1, name="Тверской",
            center_lat=55.77, center_lon=37.62,
            polygon_json='[[37.61, 55.76],[37.61, 55.78],[37.64, 55.78],[37.64, 55.76]]',
        ),
        Raion(
            id=2, district_id=1, name="Басманный",
            center_lat=55.76, center_lon=37.65,
            polygon_json='[[37.64, 55.75],[37.64, 55.77],[37.67, 55.77],[37.67, 55.75]]',
        ),
        Raion(
            id=3, district_id=2, name="Кунцево",
            center_lat=55.74, center_lon=37.40,
            polygon_json='[[37.38, 55.72],[37.38, 55.76],[37.42, 55.76],[37.42, 55.72]]',
        ),
        Raion(
            id=4, district_id=3, name="Сокольники",
            center_lat=55.79, center_lon=37.68,
            polygon_json='[[37.66, 55.78],[37.66, 55.80],[37.70, 55.80],[37.70, 55.78]]',
        ),
    ]
    for d in districts: db.add(d)
    for r in raions: db.add(r)
    db.commit()
    return db
