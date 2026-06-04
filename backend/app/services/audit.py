"""
Сервис аудита — централизованная запись действий в журнал.

Использование:
    from app.services.audit import log_action

    log_action(db, user, "import_file", "Импорт 1500 нарушений",
               details={"imported": 1500, "skipped": 10}, request=request)

Принципы:
- Пишем ТОЛЬКО изменяющие действия (не GET-чтения)
- Запись в аудит не должна ронять основное действие — оборачиваем в try
- IP берём из request если передан
"""
import json
from typing import Any, Optional

from fastapi import Request
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models import AuditLog, User

log = get_logger(__name__)


# Каталог действий — добавляй сюда, не выдумывай строки в коде
class Actions:
    LOGIN = "login"
    LOGIN_FAILED = "login_failed"
    LOGOUT = "logout"
    IMPORT_FILE = "import_file"
    IMPORT_DEMO = "import_demo"
    IMPORT_MOS = "import_mos"
    DELETE_ALL = "delete_all"
    RECOMPUTE_GEO = "recompute_geo"
    RECOMPUTE_CLUSTERS = "recompute_clusters"
    SNAPSHOT_CREATE = "snapshot_create"
    SNAPSHOT_REVOKE = "snapshot_revoke"
    USER_CREATE = "user_create"
    USER_UPDATE = "user_update"


def _client_ip(request: Optional[Request]) -> Optional[str]:
    """Извлекает IP клиента, учитывая прокси (X-Forwarded-For)."""
    if request is None:
        return None
    # За реверс-прокси реальный IP в X-Forwarded-For
    xff = request.headers.get("X-Forwarded-For")
    if xff:
        return xff.split(",")[0].strip()
    if request.client:
        return request.client.host
    return None


def log_action(
    db: Session,
    user: Optional[User],
    action: str,
    description: str | None = None,
    details: dict[str, Any] | None = None,
    status: str = "success",
    request: Optional[Request] = None,
    username: str | None = None,
):
    """
    Записывает действие в журнал аудита.

    user может быть None (анонимное действие или неудачный логин) —
    тогда username берётся из параметра (например логин при неудачной попытке).
    Не бросает исключений — аудит не должен ломать основной поток.
    """
    try:
        entry = AuditLog(
            user_id=user.id if user else None,
            username=(user.username if user else username),
            action=action,
            description=description,
            details_json=json.dumps(details, ensure_ascii=False) if details else None,
            status=status,
            ip_address=_client_ip(request),
        )
        db.add(entry)
        db.commit()
    except Exception as e:
        # Аудит упал — логируем, но не роняем основное действие
        log.error("Failed to write audit log (action=%s): %s", action, e)
        try:
            db.rollback()
        except Exception:
            pass
