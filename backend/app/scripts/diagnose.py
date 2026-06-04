"""
Диагностика состояния платформы ОАТИ.

Запуск:
  docker compose exec app python -m app.scripts.diagnose

Или локально:
  cd backend && python -m app.scripts.diagnose

Скрипт проверит:
  1. Подключение к БД
  2. Наличие справочников округов/районов
  3. Наличие нарушений
  4. Привязку нарушений к district_id/raion_id
  5. Состояние кеша геоданных
"""
import sys
from pathlib import Path

# Цвета для терминала
GREEN = '\033[92m'
RED = '\033[91m'
YELLOW = '\033[93m'
BLUE = '\033[94m'
CYAN = '\033[96m'
DIM = '\033[2m'
END = '\033[0m'
BOLD = '\033[1m'


def section(title: str):
    print(f"\n{CYAN}{'═' * 60}{END}")
    print(f"{CYAN}{BOLD} {title}{END}")
    print(f"{CYAN}{'═' * 60}{END}")


def ok(msg: str):
    print(f"  {GREEN}✓{END} {msg}")


def warn(msg: str):
    print(f"  {YELLOW}⚠{END} {msg}")


def err(msg: str):
    print(f"  {RED}✗{END} {msg}")


def info(msg: str):
    print(f"  {DIM}·{END} {msg}")


def main():
    print(f"\n{BOLD}ОАТИ Геоаналитика · Диагностика{END}\n")

    # ─── 1. Импорты и подключение ───
    section("1. Подключение к БД и модели")

    try:
        from app.database import SessionLocal, engine
        from app.models import Violation, District, Raion
        from app.config import settings
        ok(f"Модули импортированы")
        info(f"DB_PATH: {settings.DB_PATH}")
        info(f"DATABASE_URL: {settings.DATABASE_URL}")
    except Exception as e:
        err(f"Не удалось импортировать модули: {e}")
        sys.exit(1)

    # Проверим существует ли файл БД
    db_file = Path(settings.DB_PATH)
    if db_file.exists():
        ok(f"Файл БД существует: {db_file} ({db_file.stat().st_size / 1024:.1f} KB)")
    else:
        warn(f"Файл БД ещё не создан: {db_file}")
        info("При старте контейнера БД создастся автоматически.")

    db = SessionLocal()

    # ─── 2. Справочники ───
    section("2. Справочники географии")

    try:
        d_count = db.query(District).count()
        r_count = db.query(Raion).count()

        if d_count == 0:
            err(f"Округов в БД: 0 — справочник пустой!")
            info("Возможные причины:")
            info("  · seed_districts() не запустился")
            info("  · нет файла backend/app/data/moscow_geo_cache.json")
            info("  · ошибка JSON парсинга")
        elif d_count < 12:
            warn(f"Округов в БД: {d_count} (ожидается 12)")
        else:
            ok(f"Округов: {d_count}")

        if r_count == 0:
            warn(f"Районов в БД: 0")
            info("Без районов /agg/raions вернёт пустой результат.")
            info("Запустите: docker compose exec app python -m app.scripts.load_real_raions")
        elif r_count < 100:
            warn(f"Районов в БД: {r_count} (ожидается ~132)")
        else:
            ok(f"Районов: {r_count}")

        # Топ-5 округов
        from sqlalchemy import func
        rows = db.query(District.code, District.name).limit(5).all()
        for code, name in rows:
            info(f"  · {code:6s} {name}")

    except Exception as e:
        err(f"Ошибка чтения справочников: {e}")

    # ─── 3. Кеш геоданных ───
    section("3. Файл кеша геоданных")

    cache_path = Path(__file__).resolve().parent.parent / "data" / "moscow_geo_cache.json"
    if cache_path.exists():
        size_kb = cache_path.stat().st_size / 1024
        ok(f"Кеш существует: {cache_path.name} ({size_kb:.1f} KB)")
        try:
            import json
            data = json.loads(cache_path.read_text())
            districts_in_cache = len(data.get("districts", []))
            raions_in_cache = len(data.get("raions", []))
            info(f"  · округов в кеше: {districts_in_cache}")
            info(f"  · районов в кеше: {raions_in_cache}")

            kuntsevo = next((r for r in data.get("raions", []) if "Кунцево" in r["name"]), None)
            if kuntsevo:
                ok(f"Кунцево: {kuntsevo.get('district_code', '?')} · "
                   f"центр ({kuntsevo['lat']:.4f}, {kuntsevo['lon']:.4f}) · "
                   f"{len(kuntsevo['polygon'])} точек")
        except Exception as e:
            err(f"Не удалось распарсить кеш: {e}")
    else:
        err(f"Кеш геоданных НЕ найден: {cache_path}")
        info("Без этого файла seed_districts() будет работать на встроенных эллипсах.")

    # ─── 4. Нарушения ───
    section("4. Состояние нарушений")

    try:
        total = db.query(Violation).count()

        if total == 0:
            warn(f"В БД нет нарушений (totalal = 0)")
            info("Загрузите данные:")
            info('  · "+500 демо" в сайдбаре, ИЛИ')
            info("  · перетащите Excel-выгрузку, ИЛИ")
            info("  · POST /api/import/mos?dataset=...&limit=500")
            db.close()
            return

        ok(f"Всего нарушений: {total:,}".replace(",", " "))

        # Привязка
        from sqlalchemy import func, distinct
        with_d = db.query(func.count(Violation.id)).filter(
            Violation.district_id.isnot(None)
        ).scalar() or 0
        with_r = db.query(func.count(Violation.id)).filter(
            Violation.raion_id.isnot(None)
        ).scalar() or 0

        d_pct = round(with_d / total * 100, 1) if total else 0
        r_pct = round(with_r / total * 100, 1) if total else 0

        if d_pct >= 80:
            ok(f"С district_id: {with_d:,} ({d_pct}%)".replace(",", " "))
        elif d_pct >= 30:
            warn(f"С district_id: {with_d:,} ({d_pct}%) — много без привязки".replace(",", " "))
        else:
            err(f"С district_id: {with_d:,} ({d_pct}%) — почти нет привязки!".replace(",", " "))
            info("Дашборд 'Округа · интенсивность' будет пустой")

        if r_pct >= 50:
            ok(f"С raion_id: {with_r:,} ({r_pct}%)".replace(",", " "))
        elif r_pct >= 10:
            warn(f"С raion_id: {with_r:,} ({r_pct}%) — много без привязки".replace(",", " "))
        else:
            err(f"С raion_id: {with_r:,} ({r_pct}%) — почти нет привязки!".replace(",", " "))
            info("Виджет 'Топ-10 районов' будет пустой")
            info("Команда для пересчёта:")
            info('  curl -X POST http://localhost:8000/api/objects/recompute-geo')

        # Статусы
        status_rows = db.query(Violation.norm_status, func.count(Violation.id)).group_by(
            Violation.norm_status
        ).all()
        info(f"\n  Распределение по статусам:")
        for status, cnt in status_rows:
            info(f"    {status or 'NULL':12s} {cnt:6,}".replace(",", " "))

        # Дополнительные поля
        with_sd = db.query(func.count(Violation.id)).filter(
            Violation.survey_date.isnot(None)
        ).scalar() or 0
        with_bh = db.query(func.count(Violation.id)).filter(
            Violation.balance_holder.isnot(None)
        ).scalar() or 0
        with_ekn = db.query(func.count(Violation.id)).filter(
            Violation.violation_name_ekn.isnot(None)
        ).scalar() or 0

        print()
        if with_sd / total >= 0.5:
            ok(f"С survey_date: {with_sd:,} ({with_sd/total*100:.0f}%) — графики активности работают".replace(",", " "))
        else:
            warn(f"С survey_date: {with_sd:,} ({with_sd/total*100:.0f}%) — графики 'часы/дни' будут редкими".replace(",", " "))

        if with_bh / total >= 0.5:
            ok(f"С balance_holder: {with_bh:,} ({with_bh/total*100:.0f}%) — виджет 'Топ-5 нарушителей' работает".replace(",", " "))
        else:
            warn(f"С balance_holder: {with_bh:,} ({with_bh/total*100:.0f}%)".replace(",", " "))

        if with_ekn / total >= 0.5:
            ok(f"С violation_name_ekn: {with_ekn:,} ({with_ekn/total*100:.0f}%) — топ-15 нарушений работает".replace(",", " "))
        else:
            warn(f"С violation_name_ekn: {with_ekn:,} ({with_ekn/total*100:.0f}%) — топ-15 будет короткий".replace(",", " "))

    except Exception as e:
        err(f"Ошибка при проверке нарушений: {e}")
        import traceback
        traceback.print_exc()

    # ─── 5. Hash marker ───
    section("5. Маркер хеша геоданных")

    hash_marker = Path(settings.DB_PATH).parent / ".geo_hash"
    if hash_marker.exists():
        saved_hash = hash_marker.read_text().strip()
        ok(f".geo_hash найден: {saved_hash}")
        info("Это значит — пересчёт геопривязки уже был сделан после изменения кеша.")
    else:
        info(".geo_hash отсутствует.")
        info("При первом старте контейнера будет пересчёт.")

    # ─── 6. Итог ───
    section("6. Что делать")

    issues = []
    if d_count == 0:
        issues.append("Справочник округов пуст — проверьте файл moscow_geo_cache.json и логи seed_districts()")
    if r_count == 0:
        issues.append("Справочник районов пуст — запустите load_real_raions")

    try:
        if total > 0 and (with_d / total) < 0.3:
            issues.append("Мало нарушений привязано к округам — запустите POST /api/objects/recompute-geo")
        if total > 0 and (with_r / total) < 0.1:
            issues.append("Мало нарушений привязано к районам — запустите POST /api/objects/recompute-geo")
    except Exception:
        pass

    if not issues:
        print(f"  {GREEN}✓ Состояние БД выглядит здоровым{END}")
        print(f"  {DIM}Если дашборды пустые — это проблема не БД, а HTTP-запросов.{END}")
        print(f"  {DIM}Откройте DevTools → Network и посмотрите ответы /api/objects/stats и /agg/*.{END}")
    else:
        for i, issue in enumerate(issues, 1):
            print(f"  {YELLOW}{i}.{END} {issue}")

    print(f"\n{DIM}Также проверьте через браузер: http://localhost:8000/api/objects/health{END}\n")

    db.close()


if __name__ == "__main__":
    main()
