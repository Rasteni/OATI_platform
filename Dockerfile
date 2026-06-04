FROM python:3.12-slim

WORKDIR /app

# Системные зависимости для openpyxl и compilations
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# Зависимости
COPY backend/requirements.txt .
RUN pip install --no-cache-dir --timeout 120 --retries 10 -r requirements.txt

# Код
COPY backend/ ./backend/
COPY frontend/ ./frontend/

# БД и uploads будут монтироваться как volume — но создадим папки на всякий случай
RUN mkdir -p /app/uploads /app/data

# Порт берётся из переменной окружения PORT, которую задаёт хостинг
# (Render/Railway передают её автоматически в рантайме). Дефолт 10000.
EXPOSE 10000

ENV PYTHONPATH=/app/backend
# SQLite в /tmp — гарантированно доступна на запись на любом хостинге
# (на Render /app может быть read-only). Данные эфемерны — это ОК для демо.
ENV DB_PATH=/tmp/oati.db

# Демо-дефолты, чтобы сервис поднялся и логин работал БЕЗ настройки env на хостинге.
# Для прод-деплоя их переопределяют через переменные окружения хостинга.
ENV DEFAULT_ADMIN_USERNAME=admin
ENV DEFAULT_ADMIN_PASSWORD=arseniy1
ENV ADMIN_FORCE_PASSWORD=true
ENV ALLOW_PUBLIC_REGISTRATION=true
ENV SECRET_KEY=oati-demo-secret-key-change-me-in-production-2026

WORKDIR /app/backend

# Shell-форма, чтобы $PORT раскрылся. Дефолт 10000 (Render default).
CMD uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-10000}
