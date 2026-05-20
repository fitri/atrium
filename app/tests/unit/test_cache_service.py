import pytest
import asyncio
from atrium.services.cache_service import InMemoryCache, CacheService


class TestInMemoryCache:
    @pytest.mark.asyncio
    async def test_set_and_get(self):
        cache = InMemoryCache(max_entries=10)
        await cache.set("key1", "value1", 60)
        assert await cache.get("key1") == "value1"

    @pytest.mark.asyncio
    async def test_get_missing(self):
        cache = InMemoryCache()
        assert await cache.get("missing") is None

    @pytest.mark.asyncio
    async def test_delete(self):
        cache = InMemoryCache()
        await cache.set("key2", "value2", 60)
        await cache.delete("key2")
        assert await cache.get("key2") is None

    @pytest.mark.asyncio
    async def test_lru_eviction(self):
        cache = InMemoryCache(max_entries=2)
        await cache.set("a", "1", 60)
        await cache.set("b", "2", 60)
        await cache.set("c", "3", 60)  # should evict 'a'
        assert await cache.get("a") is None
        assert await cache.get("b") == "2"

    @pytest.mark.asyncio
    async def test_clear_user(self):
        cache = InMemoryCache()
        await cache.set("cache:llm:user1:key1", "val1", 60)
        await cache.set("cache:llm:user1:key2", "val2", 60)
        await cache.set("cache:llm:user2:key1", "val3", 60)
        await cache.clear_user("user1")
        assert await cache.get("cache:llm:user1:key1") is None
        assert await cache.get("cache:llm:user2:key1") == "val3"


class TestCacheService:
    @pytest.mark.asyncio
    async def test_get_and_set(self):
        cache = CacheService()
        messages = [{"role": "user", "content": "hello"}]
        await cache.set("user1", "deepseek-chat", messages, "cached response")
        result = await cache.get("user1", "deepseek-chat", messages)
        assert result == "cached response"

    @pytest.mark.asyncio
    async def test_different_user_isolation(self):
        cache = CacheService()
        messages = [{"role": "user", "content": "hello"}]
        await cache.set("user1", "deepseek-chat", messages, "resp1")
        result = await cache.get("user2", "deepseek-chat", messages)
        assert result is None
