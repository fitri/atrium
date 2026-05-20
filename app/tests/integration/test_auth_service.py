import pytest
from fastapi.testclient import TestClient
from unittest.mock import MagicMock, patch, AsyncMock
from atrium.main import app

client = TestClient(app)


class TestAuthService:
    def test_login_redirect(self):
        response = client.get("/auth/login/google", follow_redirects=False)
        assert response.status_code == 302

    def test_me_requires_auth(self):
        response = client.get("/me")
        assert response.status_code == 401

    def test_refresh_without_cookie(self):
        response = client.post("/auth/refresh")
        assert response.status_code == 401

    def test_logout(self):
        response = client.post("/auth/logout")
        # Even without auth, the endpoint returns 204 (clears cookies)
        assert response.status_code == 204
