# ОАТИ · Геоаналитика

Веб-приложение для пространственной аналитики нарушений ОАТИ Москвы.
Full-stack: **FastAPI + PostgreSQL + Leaflet.js**, тёмная data-ops тема.

---

## Быстрый старт

```bash
git clone <repo>
cd oati-redesigned
docker compose up --build
```

Поднимает два контейнера: **PostgreSQL** (`oati_db`) и приложение (`oati_app`).
Открыть **http://localhost:8000**. Первый запуск — 2–3 минуты сборки, далее — несколько секунд.
Логин по умолчанию: `admin` / `arseniy1`.

Данные Postgres хранятся в Docker-volume `oati_pgdata`:
- `docker compose down` — остановить, **данные сохраняются**
- `docker compose down -v` — остановить и **стереть БД** (чистый старт)
- Postgres проброшен на `localhost:5432` — можно подключиться psql/DBeaver (логин/пароль `oati`/`oati_local_pwd`)

> **СУБД:** проект работает на PostgreSQL и локально, и на Render — одна и та же база везде, что исключает расхождения «локально работает, на проде падает». SQLite сохранён как технический fallback (для юнит-тестов и аварийного запуска без Postgres) — включается автоматически если переменная `DATABASE_URL` не задана.

---

## Тест на реальных данных

В корне проекта лежит `sample_data.xlsx` — пример выгрузки ОАТИ (~14 000 нарушений):

1. Откройте http://localhost:8000
2. Перетащите `sample_data.xlsx` в зону «Импорт данных» в сайдбаре
3. Нажмите Enter (импорт займёт ~30 секунд)
4. На карте появятся точки нарушений со статусами

Клик по любой точке — карточка нарушения с фото (загружается с pknd.mos.ru).

---

## Структура проекта

```
oati-redesigned/
│
├── Dockerfile                        # Python 3.12-slim, копирует backend + frontend
├── docker-compose.yml                # Один сервис: app на порту 8000, volume data/
├── render.yaml                       # Blueprint для деплоя на Render (Web + Postgres)
│
├── README.md                         # Этот файл
├── GEO_SETUP.md                      # Инструкция по загрузке точных границ из OSM
├── RENDER_DEPLOY.md                  # Пошаговый деплой на Render
├── AUTH.md                           # Аутентификация, роли, rate-limiting
├── MIGRATIONS.md                     # Alembic, SQLite ↔ PostgreSQL
├── TESTS.md                          # Запуск тестов
├── TROUBLESHOOTING.md                # Частые проблемы и решения
│
├── sample_data.xlsx                  # Пример выгрузки ОАТИ (~14k нарушений) для теста
│
├── backend/
│   ├── requirements.txt              # Зависимости: fastapi, sqlalchemy, h3, pandas,
│   │                                 #   scikit-learn, openpyxl, numpy, httpx и др.
│   └── app/
│       ├── __init__.py
│       │
│       ├── main.py                   # FastAPI-приложение: lifespan (init_db при старте),
│       │                             #   подключение роутеров, раздача статики фронтенда
│       │
│       ├── config.py                 # Settings: DB_PATH, DATABASE_URL, CORS, MAX_UPLOAD_MB
│       │                             #   (читается из env-переменных или дефолты)
│       │
│       ├── database.py               # SQLAlchemy engine + SessionLocal + Base
│       │                             #   PostgreSQL (DATABASE_URL) или SQLite-fallback
│       │                             #   Postgres: pool_pre_ping; SQLite-fallback: WAL-режим
│       │
│       ├── models.py                 # ORM-модели:
│       │                             #   • District  — округ (code, name, polygon_json)
│       │                             #   • Raion     — район (name, district_id, polygon_json)
│       │                             #   • Violation — нарушение (42 поля: адрес, статус,
│       │                             #       балансодержатель, подрядчик, фото-URL, lat/lon,
│       │                             #       h3_8/9/10, inferred_cluster_id, raion_id)
│       │                             #   • Photo     — локально загруженные фото (FK → Violation)
│       │
│       ├── schemas.py                # Нормализация статусов: исходный → norm_status
│       │                             #   (violation / critical / closed / pending / unknown)
│       │
│       ├── init_db.py                # Инициализация при старте:
│       │                             #   1. check_and_migrate() — авто-миграция схемы
│       │                             #   2. init_tables()       — создание таблиц
│       │                             #   3. seed_districts()    — загрузка 12 округов
│       │                             #      + 138 районов из встроенных данных (если пусто)
│       │
│       ├── data/
│       │   ├── __init__.py
│       │   ├── moscow_districts.py   # MOSCOW_DISTRICTS: 12 округов с полигонами
│       │   │                         #   Используется как fallback при старте без интернета.
│       │   │                         #   Полигоны приблизительные — для точных запустить
│       │   │                         #   bootstrap_geo.py (см. GEO_SETUP.md)
│       │   │
│       │   └── moscow_raions.py      # MOSCOW_RAIONS: 138 районов с полигонами.
│       │                             #   ЦАО(10) САО(16) СВАО(17) ВАО(15) ЮВАО(12)
│       │                             #   ЮАО(16) ЮЗАО(12) ЗАО(16) СЗАО(9)
│       │                             #   ЗелАО(5) НАО(5) ТАО(5)
│       │                             #   Загружаются автоматически при init_db.
│       │                             #   Координаты из OSM 2024, WGS84 [lon, lat].
│       │
│       ├── services/
│       │   ├── __init__.py
│       │   ├── geo.py                # Ray-casting point_in_polygon (аналог ST_Within),
│       │   │                         #   load_districts_cache(), find_district_id()
│       │   │
│       │   ├── spatial.py            # Пространственная аналитика:
│       │   │                         #   • H3-индексация (уровни 8/9/10)
│       │   │                         #   • DBSCAN-кластеризация (eps=30м, min_samples=3)
│       │   │                         #   • Нормализация улиц через regex
│       │   │                         #   • Getis-Ord Gi* (hot-spots, p<0.05)
│       │   │                         #   • Co-occurrence patterns (lift > 1.5)
│       │   │
│       │   ├── importer.py           # Импорт CSV/XLSX: маппинг 42 колонок выгрузки ОАТИ,
│       │   │                         #   геокодинг адресов без координат, пересчёт h3/clusters
│       │   │
│       │   ├── geocoder.py           # Геокодинг через Nominatim (OSM):
│       │   │                         #   нормализует московские адреса → lat/lon
│       │   │
│       │   └── mos_loader.py         # Интеграция с data.mos.ru:
│       │                             #   загрузка ордеров ОАТИ (1786), дворовых территорий
│       │                             #   (619), контейнерных площадок (623)
│       │
│       ├── api/
│       │   ├── __init__.py
│       │   │
│       │   ├── objects.py            # /api/objects/* — основной эндпоинт:
│       │   │                         #   GET  /geojson           — нарушения как GeoJSON
│       │   │                         #   GET  /stats             — KPI и графики дашборда
│       │   │                         #   GET  /filters           — значения для селектов
│       │   │                         #   GET  /cluster           — кластеризация точек
│       │   │                         #   GET  /choropleth        — хороплет по округам
│       │   │                         #   GET  /timeseries        — динамика по месяцам
│       │   │                         #   GET  /export            — Excel текущей выборки
│       │   │                         #   GET  /export-dashboard  — Excel полного дашборда (8 листов)
│       │   │                         #   GET  /h3-cells          — H3-сетка с агрегатами
│       │   │                         #   GET  /hotspots          — Getis-Ord Gi* горячие точки
│       │   │                         #   GET  /cooccurrence      — co-occurrence матрица
│       │   │                         #   GET  /inferred-clusters — DBSCAN виртуальные объекты
│       │   │                         #   GET  /agg/balance-holders
│       │   │                         #   GET  /agg/contractors
│       │   │                         #   GET  /agg/streets
│       │   │                         #   GET  /agg/activity-heatmap  — матрица час×день
│       │   │                         #   GET  /agg/inspector-activity — активность инспекторов
│       │   │                         #   GET  /agg/raions         — тепловая сетка районов
│       │   │                         #   POST /recompute-clusters — пересчёт DBSCAN/H3
│       │   │                         #   GET  /{id}              — карточка нарушения
│       │   │                         #   DELETE /                — очистить все нарушения
│       │   │
│       │   ├── districts.py          # /api/districts/* — округа и районы:
│       │   │                         #   GET /            — список округов с числом нарушений
│       │   │                         #   GET /geojson     — полигоны округов как GeoJSON
│       │   │                         #   GET /raions      — список районов
│       │   │                         #   GET /raions/geojson — полигоны районов как GeoJSON
│       │   │
│       │   └── import_data.py        # /api/import/* — импорт данных:
│       │                             #   POST /file      — загрузить CSV/XLSX
│       │                             #   POST /demo      — сгенерировать демо-данные
│       │                             #   GET  /mos/datasets     — каталог data.mos.ru
│       │                             #   GET  /mos/count        — размер датасета
│       │                             #   POST /mos              — загрузить с data.mos.ru
│       │
│       └── scripts/
│           ├── __init__.py
│           ├── bootstrap_geo.py      # ГЛАВНЫЙ скрипт обновления геоданных из OSM.
│           │                         #   Один Overpass-запрос → admin_level=5 (округа)
│           │                         #   + admin_level=8 (районы). Алгоритмы: assemble_rings,
│           │                         #   RDP-упрощение, ray-casting привязка, пересчёт БД.
│           │                         #   Режимы: --from-cache, --cache-only, --export-geojson
│           │                         #   Кеш: backend/app/data/moscow_geo_cache.json
│           │
│           ├── load_real_districts.py # Обёртка: загрузить только округа (быстрее, ~60 сек)
│           └── load_real_raions.py    # Обёртка: загрузить только районы (2–4 мин)
│
└── frontend/
    ├── index.html                    # Разметка: 12-колоночный grid-дашборд.
    │                                 #   Левая панель — фильтры, мульти-селекты, слои карты.
    │                                 #   Центр — Leaflet-карта.
    │                                 #   Правая панель — KPI, виджеты, таблицы.
    │
    ├── styles.css                    # Тёмная тема (IBM Plex Mono/Sans, фон #0d0f14,
    │                                 #   акцент #4e9eff). CSS-переменные, heat-классы
    │                                 #   .heat-0..heat-4, статусные цвета, activity-heatmap.
    │
    └── app.js                        # Вся клиентская логика (~2500 строк):
                                      #   • Leaflet-карта + 8 слоёв (округа, районы, точки,
                                      #       кластеры, теплокарта, H3, hot-spots, DBSCAN)
                                      #   • Bbox-связка карты и дашборда (400мс debounce)
                                      #   • Виджеты: donut-chart, timeline, activity-heatmap
                                      #       (7×24 матрица), hourly/weekday бары,
                                      #       grouped bars инспекторов, тепловая сетка районов
                                      #   • Экспорт Excel, импорт drag-and-drop
                                      #   • Мульти-селекты с поиском (6 категорий)
                                      #   • colorScale() и heatClass() для хороплета
```

---

## Геоданные

### Что загружается автоматически при первом старте

При запуске `init_db()` проверяет, есть ли данные в таблицах `districts` и `raions`. Если нет — загружает **встроенные** данные из `data/`:

| Файл | Содержимое |
|------|-----------|
| `moscow_districts.py` | 12 округов с приблизительными полигонами |
| `moscow_raions.py` | 138 районов с координатами из OSM 2024 |

Это работает **без интернета** — данные уже в коде.

### Обновление точных границ из OpenStreetMap

Для получения актуальных точных полигонов (нужен интернет, ~2 мин):

```bash
docker compose exec app python -m app.scripts.bootstrap_geo
```

Подробнее — в `GEO_SETUP.md`.

---

## Слои карты

| Слой | Для чего |
|------|---------|
| Округа | Хороплет по крупным территориям, фильтрация кликом |
| Районы | Детализация до уровня Жилищника |
| Точки нарушений | Контроль конкретных адресов, попап с фото |
| Кластеры | Те же точки, но при большом числе не тормозят |
| Теплокарта | Визуальная плотность для презентаций |
| H3-сетка | Главный аналитический инструмент: «история места» на трёх уровнях (8/9/10) |
| Hot-spots Gi* | Статистически значимые аномалии (Getis-Ord, p<0.05) |
| Виртуальные объекты | DBSCAN-кластеры: «хронические» проблемные точки |

Слои комбинируются. Все данные автоматически связаны с дашбордом через bbox.

---

## API

Swagger-документация: **http://localhost:8000/docs**

### Параметры фильтрации (все эндпоинты `/api/objects/*`)

```
?statuses=violation,critical
&district_ids=1,2,3
&violation_names=Переполнен контейнер
&object_kinds=ВК_Дворовые территории
&departments=ОАТИ г. Москвы
&responsibles=Иванов А.Н.
&balance_holders=ГБУ ЖИЛИЩНИК ...
&contractors=...
&criticality=Да
&only_overdue=true
&date_from=2025-01-01
&date_to=2025-12-31
&bbox=37.35,55.55,37.85,55.95
&limit=20000
```

Все параметры опциональны, множественный выбор — повторением параметра.

---

## Деплой в облако

Подробная инструкция: `RENDER_DEPLOY.md`

```bash
# Кратко: запушить в Git, на render.com выбрать Blueprint → Apply
# Render автоматически создаст Web Service + PostgreSQL.
git push origin main
```

---

## Сброс базы данных

**Автоматически** — приложение при старте применяет миграции Alembic (создаёт/обновляет схему).

**Вручную (Postgres, локально)** — `docker compose down -v` сотрёт volume `oati_pgdata`, при следующем `up` база поднимется чистой и миграции применятся заново.

**Вручную (SQLite fallback)** — удалить файл `data/oati.db`.
