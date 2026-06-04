"""ОАТИ · Геоаналитика — главный модуль FastAPI."""
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

from app.config import get_settings
from app.init_db import init_db
from app.api import objects, districts, import_data, photo_proxy, auth, snapshots, audit, users, layers
from app.core.logging import setup_logging, get_logger
from app.core.errors import register_error_handlers
from app.core.middleware import RequestLoggingMiddleware

# Настраиваем логирование ДО создания приложения чтобы lifespan и init писали в наш формат
setup_logging()
log = get_logger(__name__)

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Инициализация БД при старте. Устойчив к ошибкам:
    - Миграции обязательны (если падают — приложение не стартует)
    - seed_districts и seed_default_admin опциональны — если упали,
      логируем но продолжаем
    """
    log.info("Starting %s...", settings.APP_NAME)
    try:
        from app.init_db import run_migrations, seed_districts, seed_default_admin
        # 1. Миграции — критично
        log.info("Step 1/3: running migrations...")
        run_migrations()
        log.info("Step 1/3: migrations OK")
        # 2. Справочник округов — некритично
        log.info("Step 2/3: seeding districts...")
        try:
            seed_districts()
            log.info("Step 2/3: districts seed OK")
        except Exception as seed_err:
            log.error("Districts seed failed (non-critical, continuing): %s", seed_err, exc_info=True)
        # 3. Дефолтный админ (если БД пустая и задан DEFAULT_ADMIN_PASSWORD) — некритично
        log.info("Step 3/3: seeding default admin if needed...")
        try:
            seed_default_admin()
            log.info("Step 3/3: admin seed OK")
        except Exception as admin_err:
            log.error("Admin seed failed (non-critical, continuing): %s", admin_err, exc_info=True)
        log.info("Application startup complete — listening on /")
    except Exception as e:
        log.error("CRITICAL: DB init failed: %s", e, exc_info=True)
        raise
    yield
    log.info("Shutting down")


app = FastAPI(
    title=settings.APP_NAME,
    version="1.0.0",
    description="API для геоаналитики объектов контроля ОАТИ",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Логирование запросов + request_id для трассировки
app.add_middleware(RequestLoggingMiddleware)

# Единые обработчики ошибок — все ответы об ошибках идут в формате
# {ok: false, error_code: '...', message: '...'}
register_error_handlers(app)

app.include_router(auth.router)
app.include_router(users.router)
app.include_router(users.register_router)
app.include_router(audit.router)
app.include_router(snapshots.router)
app.include_router(objects.router)
app.include_router(districts.router)
app.include_router(import_data.router)
app.include_router(photo_proxy.router)
app.include_router(layers.router)


@app.get("/api/health")
def health():
    """
    Liveness probe — «процесс жив». НЕ лезет в БД.
    Оркестратор (Render/k8s) дёргает часто, поэтому максимально лёгкий.
    Если этот endpoint не отвечает — контейнер перезапускается.
    """
    return {"status": "ok", "app": settings.APP_NAME}


@app.get("/api/health/ready")
def readiness():
    """
    Readiness probe — «готов принимать трафик».
    Проверяет подключение к БД и применённость миграций.
    Если не готов (БД недоступна) — возвращает 503, оркестратор
    не направляет трафик пока не станет ready, но НЕ перезапускает.
    """
    from sqlalchemy import text
    from app.database import SessionLocal
    from fastapi.responses import JSONResponse

    checks = {"database": False, "migrations": None}
    db = SessionLocal()
    try:
        # Проверка соединения
        db.execute(text("SELECT 1"))
        checks["database"] = True
        # Версия миграций (если есть alembic_version)
        try:
            row = db.execute(text("SELECT version_num FROM alembic_version")).first()
            checks["migrations"] = str(row[0]) if row else None
        except Exception:
            checks["migrations"] = None
    except Exception as e:
        checks["error"] = str(e)
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "checks": checks},
        )
    finally:
        db.close()

    return {"status": "ready", "checks": checks}


# Статика фронтенда — ищем в типовых местах (Docker и локальный запуск)
def _find_frontend() -> Path | None:
    here = Path(__file__).resolve().parent
    candidates = [
        here.parent.parent / "frontend",  # локально: backend/app/main.py -> ../../frontend
        Path("/app/frontend"),            # docker: смонтированный volume
        here.parent / "frontend",         # на всякий случай
    ]
    for p in candidates:
        if p.exists() and (p / "index.html").exists():
            return p
    return None


FRONTEND_DIR = _find_frontend()
if FRONTEND_DIR:
    log.info("Frontend dir: %s", FRONTEND_DIR)
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

    # Заголовки против кеширования — критично для деплоев,
    # чтобы пользователи всегда получали свежую версию JS/CSS
    NO_CACHE_HEADERS = {
        "Cache-Control": "no-cache, no-store, must-revalidate, max-age=0",
        "Pragma": "no-cache",
        "Expires": "0",
    }

    @app.get("/")
    def root():
        return FileResponse(
            FRONTEND_DIR / "index.html",
            headers=NO_CACHE_HEADERS,
        )

    # Прямые роуты для assets, на которые ссылается index.html
    @app.get("/styles.css")
    def styles_css():
        return FileResponse(
            FRONTEND_DIR / "styles.css",
            media_type="text/css",
            headers=NO_CACHE_HEADERS,
        )

    # ES-модули фронтенда (js/core/, js/features/, js/map.js, ...).
    # Отдаём с правильным MIME — иначе браузер откажется грузить как module.
    @app.get("/js/{file_path:path}")
    def js_modules(file_path: str):
        # Защита от path traversal
        if ".." in file_path or file_path.startswith("/"):
            from fastapi import HTTPException
            raise HTTPException(404, "Not found")
        target = (FRONTEND_DIR / "js" / file_path).resolve()
        js_root = (FRONTEND_DIR / "js").resolve()
        if not str(target).startswith(str(js_root)) or not target.is_file():
            from fastapi import HTTPException
            raise HTTPException(404, "Not found")
        return FileResponse(
            target,
            media_type="application/javascript",
            headers=NO_CACHE_HEADERS,
        )

    # Публичная страница снепшота — отдаёт snapshot.html.
    # Сам токен читается клиентским JS из URL.
    @app.get("/s/{token}")
    def snapshot_page(token: str):
        snap_html = FRONTEND_DIR / "snapshot.html"
        if snap_html.exists():
            return FileResponse(snap_html, headers=NO_CACHE_HEADERS)
        # Fallback на основную страницу
        return FileResponse(FRONTEND_DIR / "index.html", headers=NO_CACHE_HEADERS)

    @app.get("/snapshot.js")
    def snapshot_js():
        return FileResponse(
            FRONTEND_DIR / "snapshot.js",
            media_type="application/javascript",
            headers=NO_CACHE_HEADERS,
        )
else:
    log.warning("Frontend not found")

    @app.get("/")
    def root():
        return {"message": "Frontend not built. API docs: /docs"}
