import pytest
from fastapi.testclient import TestClient
from atrium.main import app

client = TestClient(app)


class TestHealthEndpoints:
    def test_healthz(self):
        response = client.get("/healthz")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}

    def test_version(self):
        response = client.get("/version")
        assert response.status_code == 200
        assert "version" in response.json()

    def test_readyz(self):
        response = client.get("/readyz")
        assert response.status_code in (200, 503)
