import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from atrium.db.models import Base


@pytest_asyncio.fixture
async def db_session():
    """In-memory SQLite session for tests."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as session:
        yield session
    await engine.dispose()


@pytest.fixture
def fake_llm_provider():
    """Fake LLM provider returning deterministic responses."""
    from atrium.llm.base import LLMProvider, Message, ChatResult, StreamChunk, Usage, ModelInfo
    from typing import AsyncIterator

    class FakeLLM(LLMProvider):
        name = "fake"

        async def chat(self, messages, *, model, temperature=0.7, max_tokens=4096, timeout=60):
            return ChatResult(content="Fake response", finish_reason="stop",
                usage=Usage(prompt_tokens=10, completion_tokens=2, total_tokens=12), model="fake-model")

        async def stream_chat(self, messages, *, model, temperature=0.7, max_tokens=4096, timeout=120):
            for i, word in enumerate(["Hello", " world", "!"]):
                yield StreamChunk(content=word, index=i)
            yield StreamChunk(content="", index=-1,
                usage=Usage(prompt_tokens=10, completion_tokens=3, total_tokens=13), finish_reason="stop")

        def count_tokens(self, messages, model):
            return sum(len(m.content) for m in messages)

        def supported_models(self):
            return [ModelInfo(id="fake-model", display_name="Fake", context_window=4096, max_output_tokens=1024)]

    return FakeLLM()


@pytest_asyncio.fixture
async def test_user(db_session):
    from atrium.db.models import UserModel
    user = UserModel(id="test-user-id", email="test@example.com", display_name="Test User")
    db_session.add(user)
    await db_session.flush()
    return user
