# Тесты

Покрытие на этапе 2: backend нормализаторы, геопривязка, API endpoints, импорт.
Frontend-тесты (Playwright) — отдельный заход, пока их нет.

## Быстрый старт

```bash
bash run_tests.sh
```

Команда соберёт Docker-образ с тестовыми зависимостями (pytest, pytest-cov) и запустит весь набор. Образ кешируется — повторные запуски быстрые.

## Конкретные сценарии

```bash
# Только unit-тесты (не требуют БД, моментальные)
bash run_tests.sh -m unit

# Только integration (с in-memory БД + TestClient)
bash run_tests.sh -m integration

# Один файл
bash run_tests.sh tests/test_normalizers.py

# Один класс
bash run_tests.sh tests/test_normalizers.py::TestNormalizeBalanceHolder

# Один тест
bash run_tests.sh tests/test_normalizers.py::TestNormalizeBalanceHolder::test_deduplication

# Поиск по имени
bash run_tests.sh -k "balance_holder"

# С coverage
bash run_tests.sh --cov=app --cov-report=term-missing
```

## Структура

```
backend/
├── pytest.ini              # конфиг pytest
├── requirements-dev.txt    # pytest + pytest-asyncio + pytest-cov
└── tests/
    ├── conftest.py         # фикстуры: in-memory БД, тестовые округа/районы
    ├── test_normalizers.py # unit-тесты на нормализаторы (быстрые, без БД)
    ├── test_geo.py         # тесты point-in-polygon, find_district_id, find_raion_id
    ├── test_api.py         # тесты API endpoints через TestClient
    ├── test_importer.py    # тесты импорта Excel + нормализация на импорте
    └── test_import_flow.py # smoke-тесты полного сценария
```

## Что покрыто

### `test_normalizers.py` (unit, ~30 тестов)

Главное — гарантия что нормализаторы не сломаются:

- `normalize_violation_type`: разные регистры → канонические «Простое»/«Грубое»
- `normalize_violation_kind`: критично — «неустранимое» не должно стать «устранимым»
- `normalize_balance_holder`: 6 написаний одной организации склеиваются в 1
- `normalize_balance_holder`: разные организации остаются разными
- `normalize_person_name`: «Иванов И. И.» → «Иванов И.И.»

### `test_geo.py` (unit)

- `point_in_polygon`: квадрат, треугольник, реальный полигон Москвы
- `find_district_id`: правильный округ, точки вне Москвы, None-координаты
- `find_raion_id`: с подсказкой district_id и без

### `test_api.py` (integration)

- `/stats`: пустая БД, все статусы, просрочка, новые поля by_violation_type/kind/cross
- `/health`: пустая БД, корректные счётчики и проценты
- `/agg/data-quality`: полнота полей
- `/agg/raions`: группировка по raion_id, сортировка, district_code
- `/agg/peak-hours`: формат ответа
- `/agg/closure-velocity`: все поля
- `/timeseries`: month/week buckets, отказ от невалидного bucket
- `/agg/available-weeks`: формат

### `test_importer.py` (integration)

Главное — проверка что **нормализация применяется на импорте**:

- 6 разных написаний balance_holder → 1 запись в БД
- разные регистры violation_type → канонические Простое/Грубое
- строки без координат пропускаются (skipped счётчик)
- дубликаты по technical_id отсеиваются
- геопривязка работает на импорте (district_id и raion_id проставляются)

### `test_import_flow.py` (integration, smoke)

Полный сценарий: создаём demo через POST `/api/import/demo`, проверяем что нормализация прошла, geo привязка работает.

## CI/CD

Готовый к подключению в GitHub Actions:

```yaml
# .github/workflows/tests.yml (черновик)
name: Tests
on: [push, pull_request]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Run tests
        run: bash run_tests.sh
```

## Что **не** покрыто

- **Frontend** (Playwright/Cypress) — отдельный этап
- **DBSCAN кластеризация** — детерминированность зависит от scikit-learn, тестируется только косвенно через `/inferred-clusters`
- **OSM-загрузка** в bootstrap_geo — не тестируется потому что требует сетевых запросов
- **Photo proxy** — не тестируется потому что требует mos.ru

## Архитектурные замечания

- Тесты используют **in-memory SQLite** для скорости (запуск всех ~5 сек)
- Фикстура `db_with_districts` сидит **3 округа и 4 района** для проверки геопривязки
- TestClient **переопределяет get_db** через `dependency_overrides` — все запросы идут в тестовую БД
- Тесты разделены маркерами `unit` / `integration` чтобы можно было прогнать только быстрые
