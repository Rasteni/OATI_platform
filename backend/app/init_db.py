"""
Инициализация БД через Alembic.

Логика на старте приложения:
1. Если БД пустая → применяем все миграции (alembic upgrade head).
2. Если БД старая (legacy SQLite без alembic_version, но с таблицами):
   - Если у неё текущая схема → штампуем head без применения миграций.
   - Если схема несовместимая → пересоздаём (только SQLite, для безопасности).
3. Если есть alembic_version → применяем недостающие миграции.

PostgreSQL никогда не пересоздаётся автоматически — там нужна явная команда.
"""
import logging
from pathlib import Path

from sqlalchemy import inspect

from app.database import engine, SessionLocal, Base
from app.config import get_settings

log = logging.getLogger(__name__)


def _alembic_config():
    """Создаёт конфиг Alembic, указывающий на правильную папку и URL текущей БД."""
    from alembic.config import Config
    backend_dir = Path(__file__).resolve().parent.parent
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", get_settings().DATABASE_URL)
    return cfg


def _has_alembic_version_table() -> bool:
    inspector = inspect(engine)
    return "alembic_version" in inspector.get_table_names()


def _has_app_tables() -> bool:
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    return "violations" in tables and "districts" in tables


def _is_modern_schema() -> bool:
    """
    Текущая ли в БД схема? Проверяем по наличию ключевых колонок.
    Если миграции уже применялись или create_all делал актуальную модель — True.
    """
    inspector = inspect(engine)
    if "violations" not in inspector.get_table_names():
        return False
    cols = {c["name"] for c in inspector.get_columns("violations")}
    required = {"h3_8", "h3_9", "h3_10", "inferred_cluster_id", "street_norm", "raion_id"}
    return required.issubset(cols) and "raions" in inspector.get_table_names()


def run_migrations():
    """
    Главная точка входа. Приводит схему к актуальному состоянию.

    Стратегия:
    A) Новая БД (нет таблиц) → alembic upgrade head создаст всё.
    B) Legacy SQLite с актуальной схемой, без alembic_version → штамп head.
    C) Legacy SQLite с несовместимой схемой → пересоздаём (только SQLite).
    D) БД с alembic_version → upgrade head (применит недостающие миграции).
    """
    from alembic import command
    settings = get_settings()
    cfg = _alembic_config()

    has_app = _has_app_tables()
    has_alembic = _has_alembic_version_table()
    is_modern = _is_modern_schema() if has_app else False

    if not has_app:
        # A) Пустая БД — применяем все миграции
        log.info("Empty DB — running all migrations")
        command.upgrade(cfg, "head")
        return

    if has_alembic:
        # D) Уже под Alembic — просто upgrade на head
        log.info("DB under Alembic control — running pending migrations")
        command.upgrade(cfg, "head")
        return

    if is_modern:
        # B) Текущая схема, но без alembic_version — штампуем
        log.info("DB has modern schema without alembic — stamping head")
        command.stamp(cfg, "head")
        return

    # C) Несовместимая legacy схема
    if settings.IS_SQLITE:
        log.warning("=" * 60)
        log.warning("Несовместимая старая схема SQLite — пересоздаём БД")
        log.warning("Старые данные потеряются. Это нормально для dev.")
        log.warning("=" * 60)
        db_path = Path(settings.DB_PATH)
        engine.dispose()
        try:
            db_path.unlink()
            log.info("Deleted: %s", db_path)
        except Exception as e:
            log.error("Failed to delete %s: %s", db_path, e)
            raise
        # Воссоздадим через миграции
        # Engine придётся пересоздать — но он уже отвязан, новые сессии увидят свежий файл
        from app.database import _make_engine
        new_engine = _make_engine()
        cfg.set_main_option("sqlalchemy.url", settings.DATABASE_URL)
        command.upgrade(cfg, "head")
    else:
        # PostgreSQL — никогда не дропаем сами
        raise RuntimeError(
            "Несовместимая схема в PostgreSQL. Запустите вручную:\n"
            "  alembic upgrade head\n"
            "или мигрируйте данные через scripts/migrate_sqlite_to_pg.py"
        )


def seed_districts():
    """
    Загрузка справочника округов и районов Москвы С РЕАЛЬНЫМИ границами.

    ВАЖНО: источник геометрии — moscow_geo_cache.json (реальные контуры из OSM,
    ~90 точек на округ, изломанные границы). НЕ статические данные — там
    синтетические овалы (~30 точек по кругу), из-за которых округа на карте
    выглядели как эллипсы. Кеш содержит {districts:[...], raions:[...]} с полями
    code/name/full_name/polygon/osm_id и district_code у районов.

    Полигон конвертируется в polygon_json (JSON-строка) под модель.
    """
    import json
    from pathlib import Path
    from app.models import District, Raion

    db = SessionLocal()
    try:
        count = db.query(District).count()
        if count > 0:
            log.info("Districts already seeded: %d", count)
            return

        cache_path = Path(__file__).parent / "data" / "moscow_geo_cache.json"
        if not cache_path.exists():
            log.error("moscow_geo_cache.json не найден — округа не загружены")
            return

        with open(cache_path, encoding="utf-8") as f:
            cache = json.load(f)

        districts_data = cache.get("districts", [])
        raions_data = cache.get("raions", [])

        log.info("Seeding %d districts from geo_cache (real OSM boundaries)...", len(districts_data))
        for d in districts_data:
            polygon = d.get("polygon")
            district = District(
                code=d["code"],
                name=d["name"],
                full_name=d.get("full_name", d["name"]),
                polygon_json=json.dumps(polygon) if polygon is not None else "[]",
            )
            db.add(district)
        db.commit()
        log.info("Loaded %d districts", len(districts_data))

        # Районы — привязка к округу по district_code
        if raions_data:
            log.info("Seeding %d raions...", len(raions_data))
            code_to_id = {d.code: d.id for d in db.query(District).all()}
            loaded = 0
            for r in raions_data:
                polygon = r.get("polygon")
                district_id = code_to_id.get(r.get("district_code"))
                raion = Raion(
                    name=r["name"],
                    district_id=district_id,
                    polygon_json=json.dumps(polygon) if polygon is not None else "[]",
                )
                db.add(raion)
                loaded += 1
            db.commit()
            log.info("Loaded %d raions", loaded)
    except Exception as e:
        log.error("seed_districts failed: %s", e, exc_info=True)
        db.rollback()
        raise
    finally:
        db.close()


def seed_default_admin():
    """
    Создаёт первого админа из переменных окружения, если в БД ещё нет ни одного пользователя.

    Зачем это нужно: на бесплатном Render нет Shell-доступа к контейнеру, поэтому
    нельзя зайти и руками выполнить create_user. Эта функция решает курицу-и-яйцо:
    при первом запуске на чистой БД создаётся один админ, дальше он может через
    UI/API создавать других пользователей.

    Переменные окружения:
      DEFAULT_ADMIN_USERNAME — логин (default: "admin")
      DEFAULT_ADMIN_PASSWORD — пароль (если не задан на пустой БД — пользователь
                              НЕ создаётся и пишется WARNING)
      ADMIN_FORCE_PASSWORD   — если "true", сбрасывает пароль админа на
                              DEFAULT_ADMIN_PASSWORD при каждом старте, даже
                              если БД уже не пустая. Нужно чтобы гарантированно
                              войти если БД осталась со старым паролем.
                              ВАЖНО: пока true — смена пароля через UI
                              откатывается при рестарте. Выключить после
                              стабилизации.

    Три случая:
      1. БД пустая → создать админа из DEFAULT_ADMIN_*
      2. БД не пустая + ADMIN_FORCE_PASSWORD=true → сбросить пароль админа
      3. БД не пустая + сброс выключен → ничего не делать
    """
    import os
    from app.models import User
    from app.core.auth import hash_password
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        username = os.environ.get("DEFAULT_ADMIN_USERNAME", "admin").strip()
        password = os.environ.get("DEFAULT_ADMIN_PASSWORD", "").strip()
        force = os.environ.get("ADMIN_FORCE_PASSWORD", "false").lower() in ("true", "1", "yes")

        existing_count = db.query(User).count()

        # ── Случай 1: БД пустая — создаём админа ──
        if existing_count == 0:
            if not password:
                log.warning(
                    "No users in DB and DEFAULT_ADMIN_PASSWORD is not set. "
                    "Nobody will be able to log in! Set DEFAULT_ADMIN_PASSWORD "
                    "in environment variables and restart the service."
                )
                return
            admin = User(
                username=username,
                password_hash=hash_password(password),
                role="admin",
                is_active=True,
                full_name="Администратор",
            )
            db.add(admin)
            db.commit()
            log.info("=" * 60)
            log.info("Default admin created: username=%r", username)
            log.info("IMPORTANT: change the password after first login!")
            log.info("=" * 60)
            return

        # ── Случай 2: БД не пустая, но включён принудительный сброс ──
        # Нужно чтобы зайти если БД осталась со старым паролем от прошлого деплоя.
        if force and password:
            admin = db.query(User).filter(User.username == username).first()
            if admin:
                admin.password_hash = hash_password(password)
                admin.role = "admin"        # на случай если кто-то разжаловал
                admin.is_active = True       # на случай если деактивирован
                db.commit()
                log.info("=" * 60)
                log.info("ADMIN_FORCE_PASSWORD=true — пароль админа %r сброшен на DEFAULT_ADMIN_PASSWORD", username)
                log.info("Поставь ADMIN_FORCE_PASSWORD=false когда стабилизируешься, иначе пароль откатывается при рестарте")
                log.info("=" * 60)
            else:
                # Админа с таким логином нет, но другие юзеры есть — создаём админа
                admin = User(
                    username=username,
                    password_hash=hash_password(password),
                    role="admin",
                    is_active=True,
                    full_name="Администратор",
                )
                db.add(admin)
                db.commit()
                log.info("ADMIN_FORCE_PASSWORD=true — создан админ %r (другие юзеры уже были)", username)
            return

        # ── Случай 3: БД не пустая, сброс выключен — ничего не делаем ──
        log.info("Users already exist (%d) — skip default admin seed", existing_count)
    except Exception as e:
        log.error("Failed to seed default admin: %s", e, exc_info=True)
        db.rollback()
    finally:
        db.close()


def init_db():
    """Главная точка инициализации. Вызывается из main.py при старте."""
    run_migrations()
    seed_districts()
    seed_default_admin()


# Сохраняем старый алиас для обратной совместимости
check_and_migrate = run_migrations
init_tables = run_migrations
