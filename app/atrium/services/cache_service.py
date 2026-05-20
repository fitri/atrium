import hashlib
import json
from collections import OrderedDict
from dataclasses import dataclass
import asyncio
import time
from atrium.config import settings
import structlog

logger = structlog.get_logger()


class CacheBackend:
    async def get(self, key: str) -> str | None: ...
    async def set(self, key: str, value: str, ttl_s: int) -> None: ...
    async def delete(self, key: str) -> None: ...
    async def clear_user(self, user_id: str) -> None: ...


class InMemoryCache(CacheBackend):
    def __init__(self, max_entries: int = 1000):
        self._store: OrderedDict = OrderedDict()
        self._expiry: dict[str, float] = {}
        self._max_entries = max_entries
        self._lock = asyncio.Lock()

    async def get(self, key: str) -> str | None:
        async with self._lock:
            if key not in self._store:
                return None
            if time.monotonic() > self._expiry.get(key, 0):
                del self._store[key]
                del self._expiry[key]
                return None
            self._store.move_to_end(key)
            return self._store[key]

    async def set(self, key: str, value: str, ttl_s: int) -> None:
        async with self._lock:
            if key in self._store:
                self._store.move_to_end(key)
            else:
                while len(self._store) >= self._max_entries:
                    self._store.popitem(last=False)
            self._store[key] = value
            self._expiry[key] = time.monotonic() + ttl_s

    async def delete(self, key: str) -> None:
        async with self._lock:
            self._store.pop(key, None)
            self._expiry.pop(key, None)

    async def clear_user(self, user_id: str) -> None:
        prefix = f"cache:llm:{user_id}:"
        async with self._lock:
            to_delete = [k for k in self._store if k.startswith(prefix)]
            for k in to_delete:
                del self._store[k]
                del self._expiry[k]


class CacheService:
    def __init__(self, backend: CacheBackend | None = None):
        self.backend = backend or InMemoryCache(max_entries=settings.cache_max_entries)
        self._in_flight: dict[str, asyncio.Event] = {}
        self._inflight_lock = asyncio.Lock()

    def _make_key(self, user_id: str, model: str, messages: list[dict]) -> str:
        canonical = json.dumps(
            [{"role": m["role"], "content": m["content"]} for m in messages], sort_keys=True)
        message_hash = hashlib.sha256(canonical.encode()).hexdigest()
        return f"cache:llm:{user_id}:{model}:{message_hash}"

    async def get(self, user_id: str, model: str, messages: list[dict]) -> str | None:
        key = self._make_key(user_id, model, messages)
        value = await self.backend.get(key)
        if value:
            logger.debug("cache_hit", user_id=user_id, model=model)
        return value

    async def set(self, user_id: str, model: str, messages: list[dict], response: str) -> None:
        key = self._make_key(user_id, model, messages)
        await self.backend.set(key, response, settings.cache_ttl_s)

    async def get_or_compute(self, user_id, model, messages, computer):
        key = self._make_key(user_id, model, messages)
        cached = await self.backend.get(key)
        if cached:
            return cached
        async with self._inflight_lock:
            if key in self._in_flight:
                event = self._in_flight[key]
            else:
                event = asyncio.Event()
                self._in_flight[key] = event
        if event.is_set():
            return await self.backend.get(key)
        await event.wait()
        cached_again = await self.backend.get(key)
        if cached_again:
            return cached_again
        try:
            result = await computer()
            await self.backend.set(key, result, settings.cache_ttl_s)
            return result
        finally:
            async with self._inflight_lock:
                ev = self._in_flight.pop(key, None)
                if ev:
                    ev.set()
