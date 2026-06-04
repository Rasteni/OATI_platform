"""
Загрузка муниципальных районов Москвы (~125 шт.).

Этот скрипт теперь является тонкой обёрткой над bootstrap_geo.py.
Рекомендуется запускать bootstrap_geo.py напрямую — он загружает
и округа и районы за один запрос.

Запуск (рекомендуется):
    docker compose exec app python -m app.scripts.bootstrap_geo

Или только районы (округа должны уже быть в БД):
    docker compose exec app python -m app.scripts.load_real_raions
"""
import sys
import logging
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s")
log = logging.getLogger(__name__)

OVERPASS_QUERY_RAIONS_ONLY = """
[out:json][timeout:180];
rel["name"="Москва"]["admin_level"="4"]->.moscow;
area.moscow->.msk;
(
  relation["admin_level"="8"](area.msk);
);
out geom qt;
"""


def load_raions():
    from app.scripts.bootstrap_geo import (
        fetch_overpass, parse_elements, save_cache,
        write_to_db, CACHE_PATH, assign_district
    )
    import json

    log.info("Загрузка муниципальных районов Москвы из OSM (admin_level=8)...")
    log.info("Это займёт 2-4 минуты...")

    # Проверим что округа есть в кеше или БД
    districts = []
    if CACHE_PATH.exists():
        with open(CACHE_PATH) as f:
            cached = json.load(f)
        districts = cached.get("districts", [])

    if not districts:
        log.warning("Кеш округов не найден — загружаем вместе с районами через bootstrap_geo")
        from app.scripts.bootstrap_geo import main as bootstrap_main
        sys.argv = [sys.argv[0]]  # без аргументов
        bootstrap_main()
        return

    raw = fetch_overpass(OVERPASS_QUERY_RAIONS_ONLY)
    elements = raw.get("elements", [])
    _, raions = parse_elements(elements)

    # Привязываем к округам
    for r in raions:
        r["district_code"] = assign_district(r["lat"], r["lon"], districts)

    log.info("Найдено %d районов", len(raions))
    save_cache(districts, raions)
    write_to_db(districts, raions)
    log.info("Готово. Загружено %d районов.", len(raions))


if __name__ == "__main__":
    load_raions()
