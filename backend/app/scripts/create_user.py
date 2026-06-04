"""
CLI: создание пользователя (обычно первого админа).

Использование:
    # Интерактивно
    python -m app.scripts.create_user

    # Сразу с параметрами (для bootstrap в docker)
    python -m app.scripts.create_user \\
        --username admin \\
        --password "strong-password" \\
        --role admin \\
        --full-name "Иванов Иван Иванович"

    # Сбросить пароль существующего пользователя
    python -m app.scripts.create_user --reset --username admin --password "new-pwd"
"""
import argparse
import getpass
import logging
import sys
from pathlib import Path

# Для запуска из проекта
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger(__name__)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--username", help="Логин пользователя")
    parser.add_argument("--password", help="Пароль (если не задан — спросим интерактивно)")
    parser.add_argument("--role", choices=["admin", "user"], default="admin", help="Роль (default: admin)")
    parser.add_argument("--full-name", help="ФИО")
    parser.add_argument("--email", help="Email (опционально)")
    parser.add_argument("--district-code", help="Код округа для ACL (например ЦАО, ВАО)")
    parser.add_argument("--reset", action="store_true", help="Сбросить пароль существующему пользователю")
    args = parser.parse_args()

    # Импорт после парсинга — чтобы --help работал быстро
    from app.database import SessionLocal
    from app.models import User, District
    from app.core.auth import hash_password

    # Логин
    username = args.username
    if not username:
        username = input("Логин: ").strip()
    if not username:
        log.error("Логин обязателен")
        sys.exit(1)

    # Пароль
    password = args.password
    if not password:
        password = getpass.getpass("Пароль: ")
        if not password:
            log.error("Пароль обязателен")
            sys.exit(1)
        confirm = getpass.getpass("Повтор пароля: ")
        if password != confirm:
            log.error("Пароли не совпадают")
            sys.exit(1)

    if len(password) < 8:
        log.warning("Слабый пароль (< 8 символов). Рекомендуется длиннее.")

    db = SessionLocal()
    try:
        existing = db.query(User).filter(User.username == username).first()

        if args.reset:
            if not existing:
                log.error("Пользователь %r не найден (--reset)", username)
                sys.exit(1)
            existing.password_hash = hash_password(password)
            db.commit()
            log.info("Пароль сброшен для пользователя %r", username)
            return

        if existing:
            log.error("Пользователь %r уже существует. Используйте --reset для смены пароля.", username)
            sys.exit(1)

        # Округ — опционально
        district_id = None
        if args.district_code:
            d = db.query(District).filter(District.code == args.district_code.upper()).first()
            if not d:
                log.error("Округ с кодом %r не найден. Доступные:", args.district_code)
                for row in db.query(District).all():
                    log.error("  %s — %s", row.code, row.name)
                sys.exit(1)
            district_id = d.id

        user = User(
            username=username,
            password_hash=hash_password(password),
            role=args.role,
            full_name=args.full_name,
            email=args.email,
            district_id=district_id,
            is_active=True,
        )
        db.add(user)
        db.commit()

        log.info("=" * 50)
        log.info("Создан пользователь:")
        log.info("  Логин: %s", username)
        log.info("  Роль:  %s", args.role)
        if district_id:
            log.info("  Округ: %s", args.district_code)
        log.info("=" * 50)
    finally:
        db.close()


if __name__ == "__main__":
    main()
