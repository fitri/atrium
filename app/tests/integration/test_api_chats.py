import pytest
from fastapi.testclient import TestClient
from atrium.main import app

client = TestClient(app)


class TestChatsAPI:
    def test_list_chats_requires_auth(self):
        response = client.get("/chats")
        assert response.status_code == 401

    def test_create_chat_requires_auth(self):
        response = client.post("/chats", json={"title": "Test Chat"})
        assert response.status_code == 401

    def test_get_chat_requires_auth(self):
        response = client.get("/chats/some-id")
        assert response.status_code == 401
