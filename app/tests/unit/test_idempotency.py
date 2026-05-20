import pytest
import asyncio
from datetime import datetime, timezone, timedelta
from atrium.reliability.idempotency import IdempotencyStore, IdempotencyConflictError


class TestIdempotencyStore:
    @pytest.mark.asyncio
    async def test_put_and_get(self, db_session):
        body = {"content": "hello", "model": "deepseek-chat"}
        await IdempotencyStore.put(db_session, "key-1", "user-1", body, '{"status": "ok"}', 200)
        await db_session.flush()

        result = await IdempotencyStore.get(db_session, "key-1", "user-1")
        assert result is not None
        assert result["status_code"] == 200

    @pytest.mark.asyncio
    async def test_get_nonexistent(self, db_session):
        result = await IdempotencyStore.get(db_session, "nonexistent", "user-1")
        assert result is None

    @pytest.mark.asyncio
    async def test_conflict_detection_same_key_different_body(self, db_session):
        body1 = {"content": "hello"}
        body2 = {"content": "world"}
        await IdempotencyStore.put(db_session, "key-2", "user-1", body1, '{"status": "ok"}', 200)
        await db_session.flush()

        with pytest.raises(IdempotencyConflictError):
            await IdempotencyStore.check_conflict(db_session, "key-2", "user-1", body2)

    @pytest.mark.asyncio
    async def test_no_conflict_same_key_same_body(self, db_session):
        body = {"content": "hello"}
        await IdempotencyStore.put(db_session, "key-3", "user-1", body, '{"status": "ok"}', 200)
        await db_session.flush()

        # Should not raise
        await IdempotencyStore.check_conflict(db_session, "key-3", "user-1", body)

    @pytest.mark.asyncio
    async def test_different_user_isolation(self, db_session):
        body = {"content": "hello"}
        await IdempotencyStore.put(db_session, "key-4", "user-1", body, '{"status": "ok"}', 200)
        await db_session.flush()

        result = await IdempotencyStore.get(db_session, "key-4", "user-2")
        assert result is None
