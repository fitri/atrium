import json
from datetime import datetime, timezone
import structlog
from atrium.config import settings

logger = structlog.get_logger()


class ChatService:
    def __init__(self, cache_service, context_builder, circuit_breaker, llm_registry_get):
        self._cache = cache_service
        self._context_builder = context_builder
        self._circuit_breaker = circuit_breaker
        self._llm_get = llm_registry_get

    async def process_message(self, session, chat, user_id: str, content: str, model: str, temperature: float = 0.7, max_tokens: int = 4096, stream: bool = True):
        from atrium.db.models import MessageModel
        from sqlalchemy import select

        # 1. Create user message
        user_msg = MessageModel(
            chat_id=chat.id, role="user", content=content,
            status="completed", token_count=0, model=model,
        )
        session.add(user_msg)
        chat.message_count += 1
        chat.updated_at = datetime.now(timezone.utc)

        # 2. Outbox event
        from atrium.db.models import OutboxEventModel
        outbox = OutboxEventModel(
            aggregate_type="chat", aggregate_id=chat.id,
            event_type="message.created",
            payload_json=json.dumps({"message_id": user_msg.id, "role": "user"}),
        )
        session.add(outbox)

        # 3. Create assistant message placeholder
        assistant_msg = MessageModel(
            chat_id=chat.id, role="assistant", content="",
            status="pending", token_count=0, model=model, parent_id=user_msg.id,
        )
        session.add(assistant_msg)

        return {"user_message_id": str(user_msg.id), "assistant_message_id": str(assistant_msg.id)}

    async def update_message_status(self, session, message_id: str, status: str, content: str = "", token_count: int = 0, error: str | None = None):
        from atrium.db.models import MessageModel
        from sqlalchemy import select
        result = await session.execute(select(MessageModel).where(MessageModel.id == message_id))
        msg = result.scalar_one_or_none()
        if msg:
            msg.status = status
            if content:
                msg.content = content
            if token_count:
                msg.token_count = token_count
            if error:
                msg.error = error
            if status in ("completed", "error", "cancelled"):
                msg.completed_at = datetime.now(timezone.utc)

    async def verify_chat_ownership(self, session, chat_id: str, user_id: str):
        from atrium.db.models import ChatModel
        from sqlalchemy import select
        result = await session.execute(
            select(ChatModel).where(ChatModel.id == chat_id, ChatModel.user_id == user_id)
        )
        chat = result.scalar_one_or_none()
        if not chat:
            return None
        if chat.is_archived:
            raise ValueError("CHAT_ARCHIVED")
        return chat
