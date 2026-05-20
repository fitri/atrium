import asyncio
import json
import time
from datetime import datetime, timezone
import structlog
from atrium.config import settings
from atrium.db.models import OutboxEventModel
from sqlalchemy import select, and_

logger = structlog.get_logger()


class OutboxWorker:
    def __init__(self):
        self._running = False
        self._task = None
        self._dispatchers: dict[str, callable] = {}

    def register_dispatcher(self, event_type: str, handler: callable):
        self._dispatchers[event_type] = handler

    async def start(self):
        if not settings.outbox_enabled:
            logger.info("outbox_disabled")
            return
        self._running = True
        self._task = asyncio.create_task(self._loop())
        logger.info("outbox_worker_started")

    async def stop(self):
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("outbox_worker_stopped")

    async def _loop(self):
        while self._running:
            try:
                await self._tick()
            except Exception:
                logger.exception("outbox_tick_error")
            await asyncio.sleep(settings.outbox_poll_interval_s)

    async def _tick(self):
        from atrium.db.session import async_session_factory
        async with async_session_factory() as session:
            async with session.begin():
                now = datetime.now(timezone.utc)
                result = await session.execute(
                    select(OutboxEventModel)
                    .where(and_(
                        OutboxEventModel.status == "pending",
                        OutboxEventModel.available_at <= now,
                    ))
                    .order_by(OutboxEventModel.created_at)
                    .limit(settings.outbox_batch_size)
                    .with_for_update(skip_locked=True)
                )
                events = result.scalars().all()
                if not events:
                    return
                for event in events:
                    try:
                        await self._dispatch(event)
                        event.status = "dispatched"
                        event.dispatched_at = now
                    except Exception as e:
                        event.attempts += 1
                        event.last_error = str(e)
                        if event.attempts >= settings.outbox_max_retries:
                            event.status = "dead"
                            logger.error("outbox_dead", event_id=event.id, error=str(e))
                        else:
                            backoff = settings.outbox_retry_backoff_base_s * (settings.outbox_retry_backoff_multiplier ** (event.attempts - 1))
                            event.available_at = datetime.fromtimestamp(time.time() + backoff, tz=timezone.utc)
                            logger.warning("outbox_retry", event_id=event.id, attempt=event.attempts, backoff_s=backoff)

    async def _dispatch(self, event: OutboxEventModel):
        handler = self._dispatchers.get(event.event_type)
        if handler:
            payload = json.loads(event.payload_json)
            await handler(event.event_type, payload)
