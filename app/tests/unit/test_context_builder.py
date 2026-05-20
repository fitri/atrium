import pytest
from unittest.mock import MagicMock
from atrium.services.context_builder import ContextBuilder
from atrium.services.token_counter import TokenCounter

class FakeChat:
    def __init__(self, messages=None):
        self.id = "chat-1"
        self.messages = messages or []


class FakeMessage:
    def __init__(self, role, content):
        self.role = role
        self.content = content


class TestContextBuilder:
    def setup_method(self):
        self.counter = TokenCounter()
        self.builder = ContextBuilder(self.counter, model_context_window=128000)

    @pytest.mark.asyncio
    async def test_build_with_no_existing_messages(self):
        chat = FakeChat(messages=[])
        result = await self.builder.build(chat, "hello")
        assert len(result.messages) == 1
        assert result.messages[0]["content"] == "hello"
        assert result.messages[0]["role"] == "user"
        assert result.token_count > 0

    @pytest.mark.asyncio
    async def test_build_with_system_prompt(self):
        chat = FakeChat(messages=[])
        result = await self.builder.build(chat, "hello", system_prompt="You are helpful")
        assert result.messages[0]["role"] == "system"
        assert result.messages[0]["content"] == "You are helpful"
        assert result.messages[1]["role"] == "user"

    @pytest.mark.asyncio
    async def test_build_includes_existing_messages(self):
        chat = FakeChat(messages=[
            FakeMessage("user", "what is python"),
            FakeMessage("assistant", "Python is a programming language"),
        ])
        result = await self.builder.build(chat, "tell me more")
        assert len(result.messages) >= 3
