"""
Тесты журнала аудита:
- запись действий (login, login_failed, delete)
- просмотр только админом
- фильтры
"""
import pytest


pytestmark = pytest.mark.integration


@pytest.fixture
def db_with_users(db_with_districts):
    from app.models import User
    from app.core.auth import hash_password
    admin = User(username="admin", password_hash=hash_password("pwd"),
                 role="admin", is_active=True)
    user = User(username="user", password_hash=hash_password("pwd"),
                role="user", is_active=True)
    db_with_districts.add_all([admin, user])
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


class TestAuditRecording:
    def test_login_recorded(self, client):
        client.post("/api/auth/login", json={"username": "admin", "password": "pwd"})
        r = client.get("/api/audit?action=login")
        assert r.status_code == 200
        items = r.json()["items"]
        assert any(i["username"] == "admin" and i["action"] == "login" for i in items)

    def test_failed_login_recorded(self, client):
        client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
        # Логинимся как админ чтобы посмотреть журнал
        client.post("/api/auth/login", json={"username": "admin", "password": "pwd"})
        r = client.get("/api/audit?action=login_failed")
        items = r.json()["items"]
        assert any(i["action"] == "login_failed" for i in items)
        # Статус failure
        failed = [i for i in items if i["action"] == "login_failed"]
        assert all(i["status"] == "failure" for i in failed)

    def test_delete_all_recorded(self, client):
        client.post("/api/auth/login", json={"username": "admin", "password": "pwd"})
        client.delete("/api/objects/")
        r = client.get("/api/audit?action=delete_all")
        items = r.json()["items"]
        assert any(i["action"] == "delete_all" for i in items)


class TestAuditAccess:
    def test_requires_admin(self, client):
        # Не залогинен
        r = client.get("/api/audit")
        assert r.status_code == 401

    def test_user_forbidden(self, client):
        client.post("/api/auth/login", json={"username": "user", "password": "pwd"})
        r = client.get("/api/audit")
        assert r.status_code == 403

    def test_admin_allowed(self, client):
        client.post("/api/auth/login", json={"username": "admin", "password": "pwd"})
        r = client.get("/api/audit")
        assert r.status_code == 200


class TestAuditFilters:
    def test_filter_by_status(self, client):
        client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
        client.post("/api/auth/login", json={"username": "admin", "password": "pwd"})
        r = client.get("/api/audit?status=failure")
        items = r.json()["items"]
        assert all(i["status"] == "failure" for i in items)

    def test_actions_list(self, client):
        client.post("/api/auth/login", json={"username": "admin", "password": "pwd"})
        r = client.get("/api/audit/actions")
        assert r.status_code == 200
        assert "login" in r.json()["actions"]
