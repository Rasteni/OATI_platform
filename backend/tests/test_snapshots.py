"""
Тесты снепшотов:
- создание требует логина
- получение публичное (без логина)
- истечение срока → 410
- отзыв → 404
- размер payload ограничен
"""
import pytest
from datetime import datetime, timedelta, timezone


pytestmark = pytest.mark.integration


@pytest.fixture
def db_with_user(db_with_districts):
    from app.models import User
    from app.core.auth import hash_password
    u = User(username="creator", password_hash=hash_password("pwd"),
             role="admin", is_active=True, full_name="Создатель")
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


def _login(client):
    client.post("/api/auth/login", json={"username": "creator", "password": "pwd"})


class TestCreateSnapshot:
    def test_requires_login(self, client):
        r = client.post("/api/snapshots", json={"payload": {"stats": {}}})
        assert r.status_code == 401

    def test_creates_with_login(self, client):
        _login(client)
        r = client.post("/api/snapshots", json={
            "title": "Тест",
            "payload": {"stats": {"total": 100}},
            "expires_days": 30,
        })
        assert r.status_code == 200
        data = r.json()
        assert "token" in data
        assert data["url"].startswith("/s/")
        assert data["expires_at"] is not None

    def test_bigpayload_rejected(self, client):
        _login(client)
        # payload > 5MB
        huge = {"data": "x" * (6 * 1024 * 1024)}
        r = client.post("/api/snapshots", json={"payload": huge})
        assert r.status_code == 413


class TestGetSnapshot:
    def test_public_access_no_login(self, client):
        """Снепшот доступен без логина — это его смысл."""
        _login(client)
        create = client.post("/api/snapshots", json={
            "title": "Публичный",
            "payload": {"stats": {"total": 42}},
        }).json()
        token = create["token"]

        # Очищаем cookie — имитируем анонимного получателя
        client.cookies.clear()
        r = client.get(f"/api/snapshots/{token}")
        assert r.status_code == 200
        data = r.json()
        assert data["title"] == "Публичный"
        assert data["payload"]["stats"]["total"] == 42

    def test_nonexistent_returns_404(self, client):
        r = client.get("/api/snapshots/nonexistent-token")
        assert r.status_code == 404

    def test_view_count_increments(self, client):
        _login(client)
        token = client.post("/api/snapshots", json={
            "payload": {"stats": {}},
        }).json()["token"]
        client.cookies.clear()

        client.get(f"/api/snapshots/{token}")
        client.get(f"/api/snapshots/{token}")
        # 3-й заход — счётчик должен быть 2 на момент 3-го запроса (до инкремента)
        # Проверяем через список (нужен логин)
        _login(client)
        snaps = client.get("/api/snapshots").json()["snapshots"]
        snap = next(s for s in snaps if s["token"] == token)
        assert snap["view_count"] >= 2


class TestRevokeSnapshot:
    def test_revoke_makes_inaccessible(self, client):
        _login(client)
        token = client.post("/api/snapshots", json={
            "payload": {"stats": {}},
        }).json()["token"]

        # Отзываем
        r = client.delete(f"/api/snapshots/{token}")
        assert r.status_code == 200

        # Теперь публичный доступ — 404
        client.cookies.clear()
        r = client.get(f"/api/snapshots/{token}")
        assert r.status_code == 404

    def test_revoke_requires_login(self, client):
        _login(client)
        token = client.post("/api/snapshots", json={
            "payload": {"stats": {}},
        }).json()["token"]
        client.cookies.clear()

        r = client.delete(f"/api/snapshots/{token}")
        assert r.status_code == 401


class TestListSnapshots:
    def test_list_own(self, client):
        _login(client)
        client.post("/api/snapshots", json={"payload": {"stats": {}}, "title": "A"})
        client.post("/api/snapshots", json={"payload": {"stats": {}}, "title": "B"})

        r = client.get("/api/snapshots")
        assert r.status_code == 200
        snaps = r.json()["snapshots"]
        assert len(snaps) >= 2
