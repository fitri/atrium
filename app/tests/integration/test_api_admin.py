import pytest
from fastapi.testclient import TestClient
from atrium.main import app

client = TestClient(app)


class TestAdminAPI:
    def test_outbox_list_requires_auth(self):
        response = client.get("/admin/outbox")
        assert response.status_code == 401

    def test_outbox_stats_requires_auth(self):
        response = client.get("/admin/outbox/stats")
        assert response.status_code == 401
