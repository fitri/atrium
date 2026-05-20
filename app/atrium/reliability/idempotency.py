import hashlib
import json
from datetime import datetime, timezone, timedelta

IDEMPOTENCY_TTL_HOURS = 24


class IdempotencyConflictError(Exception):
    def __init__(self, key: str):
        super().__init__(f"Idempotency key conflict: {key}")


class IdempotencyStore:

    @staticmethod
    async def get(session, key: str, user_id: str) -> dict | None:
        from atrium.db.models import IdempotencyKeyModel
        from sqlalchemy import select
        result = await session.execute(
            select(IdempotencyKeyModel).where(
                IdempotencyKeyModel.key == key,
                IdempotencyKeyModel.user_id == user_id,
                IdempotencyKeyModel.expires_at > datetime.now(timezone.utc),
            )
        )
        entry = result.scalar_one_or_none()
        if entry:
            return {
                "response_json": entry.response_json,
                "status_code": entry.status_code,
                "request_hash": entry.request_hash,
            }
        return None

    @staticmethod
    async def put(session, key: str, user_id: str, request_body: dict, response_json: str, status_code: int) -> None:
        from atrium.db.models import IdempotencyKeyModel
        request_hash = hashlib.sha256(json.dumps(request_body, sort_keys=True).encode()).hexdigest()
        entry = IdempotencyKeyModel(
            key=key, user_id=user_id, request_hash=request_hash,
            response_json=response_json, status_code=status_code,
            created_at=datetime.now(timezone.utc),
            expires_at=datetime.now(timezone.utc) + timedelta(hours=IDEMPOTENCY_TTL_HOURS),
        )
        session.add(entry)

    @staticmethod
    async def check_conflict(session, key: str, user_id: str, request_body: dict) -> None:
        current_hash = hashlib.sha256(json.dumps(request_body, sort_keys=True).encode()).hexdigest()
        existing = await IdempotencyStore.get(session, key, user_id)
        if existing and existing["request_hash"] != current_hash:
            raise IdempotencyConflictError(key)
