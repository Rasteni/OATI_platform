"""
Тесты health/readiness probes.
"""
import pytest


pytestmark = pytest.mark.integration


@pytest.fixture
def client(db_with_districts):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.database import get_db

    def override_get_db():
        yield db_with_districts

    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app)
    app.dependency_overrides.clear()


class TestHealthProbes:
    def test_liveness_ok(self, client):
        r = client.get("/api/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"

    def test_readiness_checks_db(self, client):
        r = client.get("/api/health/ready")
        assert r.status_code == 200
        data = r.json()
        assert data["status"] == "ready"
        assert data["checks"]["database"] is True

    def test_liveness_does_not_touch_db(self, client):
        # Liveness должен отвечать даже без БД — просто проверяем что не падает
        r = client.get("/api/health")
        assert r.status_code == 200
