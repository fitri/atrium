from fastapi import APIRouter, Depends, HTTPException, Request, Query
from sqlalchemy import select, func
import structlog

from atrium.db.session import async_session_factory
from atrium.db.models import OutboxEventModel
from atrium.api.deps import require_admin
from atrium.config import settings

logger = structlog.get_logger()
router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/outbox")
async def list_outbox(
    status: str | None = Query(None),
    limit: int = Query(20, ge=1, le=100),
    user=Depends(require_admin),
):
    async with async_session_factory() as session:
        if status:
            result = await session.execute(
                select(OutboxEventModel).where(OutboxEventModel.status == status)
                .order_by(OutboxEventModel.created_at.desc()).limit(limit)
            )
        else:
            result = await session.execute(
                select(OutboxEventModel).order_by(OutboxEventModel.created_at.desc()).limit(limit)
            )
        events = result.scalars().all()
        return {"data": [
            {
                "id": e.id, "aggregate_type": e.aggregate_type, "aggregate_id": e.aggregate_id,
                "event_type": e.event_type, "status": e.status, "attempts": e.attempts,
                "last_error": e.last_error, "created_at": e.created_at.isoformat(),
                "dispatched_at": e.dispatched_at.isoformat() if e.dispatched_at else None,
            }
            for e in events
        ]}


@router.post("/outbox/{event_id}/retry")
async def retry_outbox_event(event_id: str, user=Depends(require_admin)):
    from datetime import datetime, timezone
    async with async_session_factory() as session:
        async with session.begin():
            result = await session.execute(
                select(OutboxEventModel).where(OutboxEventModel.id == event_id)
            )
            event = result.scalar_one_or_none()
            if not event:
                raise HTTPException(404, detail="Event not found")
            event.status = "pending"
            event.attempts = 0
            event.last_error = None
            event.available_at = datetime.now(timezone.utc)
            return {"data": {"status": "retrying"}}


@router.get("/outbox/stats")
async def outbox_stats(user=Depends(require_admin)):
    async with async_session_factory() as session:
        result = await session.execute(
            select(OutboxEventModel.status, func.count(OutboxEventModel.id)).group_by(OutboxEventModel.status)
        )
        stats = {row[0]: row[1] for row in result.all()}
        return {"data": stats}
