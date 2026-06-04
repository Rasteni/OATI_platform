"""
Загрузка административных округов Москвы.

Этот скрипт теперь является тонкой обёрткой над bootstrap_geo.py
который загружает и округа и районы за один запрос к OSM.

Запуск:
    docker compose exec app python -m app.scripts.bootstrap_geo

Или для загрузки только округов (без районов):
    docker compose exec app python -m app.scripts.load_real_districts
"""
import sys
import logging
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s")
log = logging.getLogger(__name__)

# ─── Overpass query только для округов (быстрее чем полный bootstrap) ───────

OVERPASS_QUERY_DISTRICTS_ONLY = """
[out:json][timeout:60];
rel["name"="Москва"]["admin_level"="4"]->.moscow;
area.moscow->.msk;
(
  relation["admin_level"="5"](area.msk);
);
out geom qt;
"""


def load_districts():
    from app.scripts.bootstrap_geo import (
        fetch_overpass, parse_elements, save_cache,
        write_to_db, CACHE_PATH
    )
    import json

    log.info("Загрузка административных округов Москвы из OSM...")
    raw = fetch_overpass(OVERPASS_QUERY_DISTRICTS_ONLY)
    elements = raw.get("elements", [])
    districts, _ = parse_elements(elements)

    if not districts:
        log.error("Округа не найдены в ответе OSM!")
        return

    log.info("Найдено %d округов", len(districts))

    # Обновляем кеш если он есть (добавляем округа, не трогаем районы)
    raions = []
    if CACHE_PATH.exists():
        with open(CACHE_PATH) as f:
            cached = json.load(f)
        raions = cached.get("raions", [])

    save_cache(districts, raions)
    write_to_db(districts, raions)
    log.info("Готово. Загружено %d округов.", len(districts))


if __name__ == "__main__":
    load_districts()
