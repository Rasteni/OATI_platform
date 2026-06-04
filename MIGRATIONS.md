# Миграции БД

Платформа использует **Alembic** для управления схемой БД. Это даёт:
- Версионирование схемы (видно какая ревизия в проде через `/api/objects/health`)
- Безопасное обновление существующих БД без потери данных
- Откат изменений (`downgrade`)
- Совместимость SQLite и PostgreSQL из одного источника правды

## Применение миграций

При старте приложения миграции применяются автоматически:
```
INFO  app.init_db: DB under Alembic control — running pending migrations
INFO  alembic.runtime.migration: Running upgrade -> 0001_initial
INFO  app.init_db: DB ready
```

Если БД уже была создана через `create_all()` без Alembic — она автоматически штампуется как `head` без потери данных:
```
INFO  app.init_db: DB has modern schema without alembic — stamping head
```

## Вручную (для отладки)

Из директории `backend/`:

```bash
# Текущая ревизия
alembic current

# История
alembic history

# Применить все миграции
alembic upgrade head

# Откатить одну миграцию назад
alembic downgrade -1

# Откатить до пустой БД (опасно)
alembic downgrade base

# Создать новую миграцию из изменений в models.py
alembic revision --autogenerate -m "add user table"
```

## Создание новой миграции

После того как ты поменял `app/models.py` (добавил колонку, индекс и т.д.):

```bash
cd backend/
# Autogenerate автоматически сравнит models.py с текущей схемой
alembic revision --autogenerate -m "add audit_log table"
```

Это создаст файл `alembic/versions/2026_06_XX_NNNN_add_audit_log_table.py`. **Обязательно** просмотри его перед коммитом — autogenerate не всегда корректно ловит все изменения (особенно переименования и изменения типов).

При следующем перезапуске приложения миграция применится автоматически.

## Миграция данных SQLite → PostgreSQL

Есть готовый CLI:

```bash
# 1. Создай пустую PostgreSQL БД (если ещё нет):
#    В Supabase / Neon / своём Postgres:
#      CREATE DATABASE oati;

# 2. Сделай бэкап SQLite (на всякий)
cp /app/data/oati.db /app/data/oati.db.backup

# 3. Запусти миграцию (внутри docker-контейнера или локально)
python -m app.scripts.migrate_sqlite_to_pg \
    --source /app/data/oati.db \
    --target "postgresql://user:password@host:5432/oati"

# С опциями:
python -m app.scripts.migrate_sqlite_to_pg \
    --source /app/data/oati.db \
    --target "postgresql://..." \
    --batch 5000 \
    --skip-tables photos

# Dry-run без копирования
python -m app.scripts.migrate_sqlite_to_pg \
    --source /app/data/oati.db \
    --target "postgresql://..." \
    --dry-run
```

Что делает скрипт:
1. Подключается к обеим БД
2. Применяет миграции на PostgreSQL — создаёт схему
3. Копирует данные по таблицам в правильном порядке (с учётом FK)
4. ID сохраняются как есть, чтобы FK не сломались
5. Обновляет PostgreSQL sequences после копирования

Безопасно для повторного запуска: использует `ON CONFLICT DO NOTHING`.

## После миграции

Перезапусти приложение с новой `DATABASE_URL`:
```bash
export DATABASE_URL="postgresql://..."
docker compose up
```

Проверь `/api/objects/health` — увидишь:
```json
{
  "database": {
    "backend": "postgresql",
    "schema_version": "0001_initial"
  },
  ...
}
```

## Откат

Если что-то пошло не так — просто убери `DATABASE_URL`, платформа вернётся на SQLite. Все данные в Postgres останутся (они НЕ удаляются автоматически), можно вернуться к Postgres позже.

## Структура

```
backend/
├── alembic.ini                  # конфиг Alembic
├── alembic/
│   ├── env.py                  # подхватывает DATABASE_URL из app.config
│   ├── script.py.mako          # шаблон для новых миграций
│   └── versions/
│       └── 2026_05_27_0001_initial.py   # стартовая миграция
└── app/
    ├── init_db.py              # вызывает alembic upgrade head при старте
    └── scripts/
        └── migrate_sqlite_to_pg.py
```
