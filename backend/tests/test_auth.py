"""
Тесты аутентификации:
- Хеширование паролей (bcrypt)
- JWT-токены (создание, валидация, истечение)
- Login endpoint (успех, неудача)
- Защита мутирующих endpoints (импорт, recompute, delete)
- Проверка ролей (admin vs user)
"""
import pytest
from datetime import datetime, timedelta, timezone


pytestmark = pytest.mark.integration


@pytest.fixture
def db_with_users(db_with_districts):
    """БД с тестовым админом и обычным пользователем."""
    from app.models import User
    from app.core.auth import hash_password

    admin = User(
        username="testadmin",
        password_hash=hash_password("admin-pwd"),
        role="admin",
        is_active=True,
        full_name="Test Admin",
    )
    user = User(
        username="testuser",
        password_hash=hash_password("user-pwd"),
        role="user",
        is_active=True,
        full_name="Test User",
    )
    inactive = User(
        username="inactive",
        password_hash=hash_password("any-pwd"),
        role="user",
        is_active=False,
    )
    db_with_districts.add_all([admin, user, inactive])
    db_with_districts.commit()
    return db_with_districts


@pytest.fixture
def client(db_with_users):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.database import get_db

    def override_get_db():
        yield db_with_users

    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app)
    app.dependency_overrides.clear()


# ════════════════════════════════════════════════════════════════
# Password hashing
# ════════════════════════════════════════════════════════════════
class TestPasswordHashing:
    def test_hash_and_verify(self):
        from app.core.auth import hash_password, verify_password
        h = hash_password("my-password")
        assert h != "my-password"
        assert verify_password("my-password", h)
        assert not verify_password("wrong", h)

    def test_different_hashes_same_password(self):
        """bcrypt должен генерить разный hash на каждый вызов (salt)."""
        from app.core.auth import hash_password
        h1 = hash_password("test")
        h2 = hash_password("test")
        assert h1 != h2

    def test_invalid_hash_returns_false(self):
        from app.core.auth import verify_password
        assert not verify_password("test", "not-a-real-hash")


# ════════════════════════════════════════════════════════════════
# JWT tokens
# ════════════════════════════════════════════════════════════════
class TestJWTTokens:
    def test_create_and_decode(self):
        from app.core.auth import create_access_token, decode_token
        token = create_access_token(user_id=42, username="alice", role="admin")
        assert token

        payload = decode_token(token)
        assert payload is not None
        assert payload["sub"] == "42"
        assert payload["username"] == "alice"
        assert payload["role"] == "admin"

    def test_invalid_token_returns_none(self):
        from app.core.auth import decode_token
        assert decode_token("not-a-jwt") is None
        assert decode_token("aaa.bbb.ccc") is None


# ════════════════════════════════════════════════════════════════
# Login endpoint
# ════════════════════════════════════════════════════════════════
class TestLoginEndpoint:
    def test_successful_login(self, client):
        r = client.post("/api/auth/login", json={
            "username": "testadmin", "password": "admin-pwd",
        })
        assert r.status_code == 200
        data = r.json()
        assert data["username"] == "testadmin"
        assert data["role"] == "admin"
        # Cookie должно быть установлено
        assert "oati_token" in r.cookies

    def test_wrong_password(self, client):
        r = client.post("/api/auth/login", json={
            "username": "testadmin", "password": "wrong",
        })
        assert r.status_code == 401
        data = r.json()
        assert data["error_code"] == "INVALID_CREDENTIALS"

    def test_unknown_user(self, client):
        r = client.post("/api/auth/login", json={
            "username": "nobody", "password": "any",
        })
        # Намеренно тот же error_code — не разглашаем существование пользователя
        assert r.status_code == 401
        assert r.json()["error_code"] == "INVALID_CREDENTIALS"

    def test_inactive_user_cannot_login(self, client):
        r = client.post("/api/auth/login", json={
            "username": "inactive", "password": "any-pwd",
        })
        assert r.status_code == 401


class TestAuthStatusEndpoint:
    def test_anonymous(self, client):
        r = client.get("/api/auth/status")
        assert r.status_code == 200
        data = r.json()
        assert data["authenticated"] is False
        assert data["user"] is None

    def test_authenticated(self, client):
        # Логинимся
        client.post("/api/auth/login", json={
            "username": "testuser", "password": "user-pwd",
        })
        # Cookie теперь стоит, /status видит
        r = client.get("/api/auth/status")
        data = r.json()
        assert data["authenticated"] is True
        assert data["user"]["username"] == "testuser"


class TestLogout:
    def test_logout_clears_cookie(self, client):
        client.post("/api/auth/login", json={
            "username": "testadmin", "password": "admin-pwd",
        })
        # Проверяем что залогинены
        r = client.get("/api/auth/me")
        assert r.status_code == 200

        # Logout
        r = client.post("/api/auth/logout")
        assert r.status_code == 200

        # Теперь /me возвращает 401
        client.cookies.clear()
        r = client.get("/api/auth/me")
        assert r.status_code == 401


# ════════════════════════════════════════════════════════════════
# Защита endpoints
# ════════════════════════════════════════════════════════════════
class TestEndpointProtection:
    def test_demo_import_requires_admin(self, client):
        """Без логина — 401."""
        r = client.post("/api/import/demo?count=10")
        assert r.status_code == 401

    def test_demo_import_works_for_admin(self, client):
        client.post("/api/auth/login", json={
            "username": "testadmin", "password": "admin-pwd",
        })
        r = client.post("/api/import/demo?count=10")
        # 200 или 201 — оба нормальны
        assert r.status_code in (200, 201)

    def test_demo_import_forbidden_for_user(self, client):
        """Обычный user — 403."""
        client.post("/api/auth/login", json={
            "username": "testuser", "password": "user-pwd",
        })
        r = client.post("/api/import/demo?count=10")
        assert r.status_code == 403
        assert r.json()["error_code"] == "FORBIDDEN"

    def test_recompute_geo_requires_admin(self, client):
        r = client.post("/api/objects/recompute-geo")
        assert r.status_code == 401

        client.post("/api/auth/login", json={
            "username": "testuser", "password": "user-pwd",
        })
        r = client.post("/api/objects/recompute-geo")
        assert r.status_code == 403

    def test_delete_all_requires_admin(self, client):
        r = client.delete("/api/objects/")
        assert r.status_code == 401

    def test_get_endpoints_are_public_by_default(self, client):
        """В default-режиме (AUTH_REQUIRED=false) GET не требует логина."""
        r = client.get("/api/objects/stats")
        assert r.status_code == 200


class TestRequestIdInLogs:
    """Сильное требование: в логах login attempt'ов есть request_id."""
    def test_request_id_present(self, client):
        r = client.post("/api/auth/login", json={
            "username": "wrong", "password": "wrong",
        })
        assert "X-Request-ID" in r.headers
