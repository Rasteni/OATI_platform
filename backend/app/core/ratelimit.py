"""
Простой in-memory rate limiter для защиты /login от перебора паролей.

Алгоритм: sliding window по ключу (обычно IP).
Хранит таймстампы попыток, отбрасывает старые, считает оставшиеся.

ОГРАНИЧЕНИЕ: память не разделяется между воркерами/инстансами.
При нескольких воркерах (gunicorn -w N) каждый считает свой счётчик —
эффективный лимит умножается на N. Для одного контейнера ОАТИ это ок.
Для масштабирования нужен Redis-backend (можно добавить позже через
тот же интерфейс check_rate_limit).
"""
import time
import threading
from collections import defaultdict, deque

# Хранилище: ключ → deque таймстампов попыток
_attempts: dict[str, deque] = defaultdict(deque)
_lock = threading.Lock()


def check_rate_limit(key: str, max_attempts: int, window_seconds: int) -> tuple[bool, int]:
    """
    Проверяет, не превышен ли лимит для ключа.

    Возвращает (allowed, retry_after_seconds):
    - allowed=True если попытка разрешена (и регистрирует её)
    - allowed=False + сколько секунд ждать до следующей попытки

    Скользящее окно: учитываются попытки за последние window_seconds.
    """
    now = time.time()
    cutoff = now - window_seconds

    with _lock:
        dq = _attempts[key]
        # Выкидываем устаревшие попытки
        while dq and dq[0] < cutoff:
            dq.popleft()

        if len(dq) >= max_attempts:
            # Лимит превышен — ждать пока самая старая попытка выйдет из окна
            retry_after = int(dq[0] + window_seconds - now) + 1
            return False, max(1, retry_after)

        # Регистрируем попытку
        dq.append(now)
        return True, 0


def reset_rate_limit(key: str):
    """Сбросить счётчик для ключа (например после успешного логина)."""
    with _lock:
        _attempts.pop(key, None)


def _cleanup_old(max_age_seconds: int = 3600):
    """
    Фоновая очистка ключей без активности — чтобы словарь не рос вечно.
    Вызывается периодически (можно из планировщика или при каждом N-ном запросе).
    """
    now = time.time()
    cutoff = now - max_age_seconds
    with _lock:
        empty_keys = [
            k for k, dq in _attempts.items()
            if not dq or dq[-1] < cutoff
        ]
        for k in empty_keys:
            _attempts.pop(k, None)
