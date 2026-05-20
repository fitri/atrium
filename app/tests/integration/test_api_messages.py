import pytest
from fastapi.testclient import TestClient
from atrium.main import app

client = TestClient(app)


class TestMessagesAPI:
    def test_list_messages_requires_auth(self):
        response = client.get("/chats/some-id/messages")
        assert response.status_code == 401

    def test_send_message_requires_auth(self):
        response = client.post("/chats/some-id/messages", json={"content": "hello"})
        assert response.status_code == 401
