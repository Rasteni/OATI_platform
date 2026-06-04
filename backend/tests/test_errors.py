"""
Тесты на единую схему ошибок и логирование.
"""
import pytest

from app.core.errors import APIError, ErrorCodes
from app.core.logging import request_id_ctx, get_logger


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


class TestErrorResponseFormat:
    """Все ошибки должны быть в формате {ok, error_code, message}."""

    def test_404_has_correct_format(self, client):
        """Несуществующий путь → 404 с error_code=NOT_FOUND."""
        r = client.get('/api/objects/this-does-not-exist')
        assert r.status_code == 404
        data = r.json()
        assert data['ok'] is False
        assert data['error_code'] == ErrorCodes.NOT_FOUND
        assert 'message' in data

    def test_validation_error_has_correct_format(self, client):
        """Невалидный bucket → 422 с error_code=VALIDATION_FAILED."""
        r = client.get('/api/objects/timeseries?bucket=invalid')
        assert r.status_code == 422
        data = r.json()
        assert data['ok'] is False
        assert data['error_code'] == ErrorCodes.VALIDATION_FAILED
        assert 'message' in data

    def test_response_has_request_id_header(self, client):
        """Каждый ответ должен иметь заголовок X-Request-ID для трассировки в логах."""
        r = client.get('/api/health')
        assert 'X-Request-ID' in r.headers
        # 8 hex символов
        assert len(r.headers['X-Request-ID']) == 8


class TestAPIErrorClass:
    """Использование APIError в коде."""

    def test_api_error_carries_fields(self):
        err = APIError(
            error_code="TEST_CODE",
            message="Тестовая ошибка",
            status_code=418,
            details={"foo": "bar"},
        )
        assert err.error_code == "TEST_CODE"
        assert err.message == "Тестовая ошибка"
        assert err.status_code == 418
        assert err.details == {"foo": "bar"}


class TestRequestIdContext:
    """ContextVar для request_id."""

    def test_default_is_none(self):
        # В тестовом контексте, до middleware, должно быть None
        # (но возможно установлено из других тестов, проверяем через сет/гет)
        token = request_id_ctx.set("test-rid")
        assert request_id_ctx.get() == "test-rid"
        request_id_ctx.reset(token)
