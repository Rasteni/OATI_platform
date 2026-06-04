"""
Тесты rate limiting на /login.

- после N неудачных попыток → 429
- успешный вход сбрасывает счётчик
- лимит по IP (разные IP не мешают друг другу)
"""
import pytest


pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def reset_limiter():
    """Очищаем счётчики перед каждым тестом — изоляция."""
    from app.core.ratelimit import _attempts, _lock
    with _lock:
        _attempts.clear()
    yield
    with _lock:
        _attempts.clear()


@pytest.fixture
def db_with_user(db_with_districts):
    from app.models import User
    from app.core.auth import hash_password
    u = User(username="admin", password_hash=hash_password("correct-pwd"),
             role="admin", is_active=True)
    db_with_districts.add(u)
    db_with_districts.commit()
    return db_with_districts


@pytest.fixture
def client(db_with_user):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.database import get_db

    def override_get_db():
        yield db_with_user

    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app)
    app.dependency_overrides.clear()


class TestRateLimitUnit:
    def test_allows_under_limit(self):
        from app.core.ratelimit import check_rate_limit
        for i in range(5):
            allowed, _ = check_rate_limit("test-key", max_attempts=5, window_seconds=60)
            assert allowed

    def test_blocks_over_limit(self):
        from app.core.ratelimit import check_rate_limit
        for i in range(5):
            check_rate_limit("test-key2", max_attempts=5, window_seconds=60)
        allowed, retry = check_rate_limit("test-key2", max_attempts=5, window_seconds=60)
        assert not allowed
        assert retry > 0

    def test_reset_clears(self):
        from app.core.ratelimit import check_rate_limit, reset_rate_limit
        for i in range(5):
            check_rate_limit("test-key3", max_attempts=5, window_seconds=60)
        reset_rate_limit("test-key3")
        allowed, _ = check_rate_limit("test-key3", max_attempts=5, window_seconds=60)
        assert allowed

    def test_separate_keys_independent(self):
        from app.core.ratelimit import check_rate_limit
        for i in range(5):
            check_rate_limit("ip-A", max_attempts=5, window_seconds=60)
        # ip-A заблокирован, ip-B свободен
        allowed_a, _ = check_rate_limit("ip-A", max_attempts=5, window_seconds=60)
        allowed_b, _ = check_rate_limit("ip-B", max_attempts=5, window_seconds=60)
        assert not allowed_a
        assert allowed_b


class TestLoginRateLimit:
    def test_repeated_failures_get_429(self, client, monkeypatch):
        # Понизим лимит для теста через переменные модуля
        import app.api.auth as auth_mod
        monkeypatch.setattr(auth_mod, "LOGIN_MAX_ATTEMPTS", 3)
        monkeypatch.setattr(auth_mod, "LOGIN_WINDOW_SECONDS", 60)

        # 3 неудачные попытки — все 401
        for i in range(3):
            r = client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
            assert r.status_code == 401

        # 4-я — 429
        r = client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
        assert r.status_code == 429
        assert r.json()["error_code"] == "RATE_LIMITED"

    def test_success_resets_counter(self, client, monkeypatch):
        import app.api.auth as auth_mod
        monkeypatch.setattr(auth_mod, "LOGIN_MAX_ATTEMPTS", 5)
        monkeypatch.setattr(auth_mod, "LOGIN_WINDOW_SECONDS", 60)

        # 2 неудачи
        for i in range(2):
            client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
        # успех — сброс
        r = client.post("/api/auth/login", json={"username": "admin", "password": "correct-pwd"})
        assert r.status_code == 200
        # после сброса снова можно ошибаться без 429
        for i in range(4):
            r = client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
            assert r.status_code == 401
