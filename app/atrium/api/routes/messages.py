import json
import asyncio
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Request, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select, and_
import structlog

from atrium.config import settings
from atrium.db.session import async_session_factory
from atrium.db.models import MessageModel, ChatModel
from atrium.schemas.message import MessageSendRequest, MessageResponse
from atrium.api.deps import get_current_user
from atrium.services.chat_service import ChatService
from atrium.services.context_builder import ContextBuilder
from atrium.services.token_counter import TokenCounter
from atrium.llm.registry import get as get_llm_provider
from atrium.reliability.circuit_breaker import CircuitBreaker

logger = structlog.get_logger()
router = APIRouter(prefix="/chats", tags=["messages"])

_chat_service = ChatService(None, None, None, get_llm_provider)

_STREAM_REGISTRY: dict[str, asyncio.Task] = {}


@router.get("/{chat_id}/messages")
async def list_messages(
    chat_id: str,
    cursor: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    request: Request = None,
):
    user = await get_current_user(request)
    async with async_session_factory() as session:
        chat_result = await session.execute(
            select(ChatModel).where(ChatModel.id == chat_id, ChatModel.user_id == user.id)
        )
        if not chat_result.scalar_one_or_none():
            from atrium.api.errors import raise_app_error
            raise_app_error("CHAT_NOT_FOUND")

        msg_query = select(MessageModel).where(MessageModel.chat_id == chat_id).order_by(MessageModel.created_at.asc()).limit(limit + 1)
        result = await session.execute(msg_query)
        messages = result.scalars().all()
        has_more = len(messages) > limit
        items = messages[:limit]
        return {
            "data": [
                {
                    "id": m.id, "chat_id": m.chat_id, "role": m.role, "content": m.content,
                    "token_count": m.token_count, "parent_id": m.parent_id, "model": m.model,
                    "status": m.status, "error": m.error,
                    "created_at": m.created_at.isoformat(),
                    "completed_at": m.completed_at.isoformat() if m.completed_at else None,
                }
                for m in items
            ],
            "pagination": {
                "cursor": items[-1].created_at.isoformat() if items else None,
                "has_more": has_more, "count": len(items),
            },
        }


@router.post("/{chat_id}/messages", status_code=202)
async def send_message(chat_id: str, body: MessageSendRequest, request: Request):
    user = await get_current_user(request)
    async with async_session_factory() as session:
        async with session.begin():
            result = await session.execute(
                select(ChatModel).where(ChatModel.id == chat_id, ChatModel.user_id == user.id)
            )
            chat = result.scalar_one_or_none()
            if not chat:
                from atrium.api.errors import raise_app_error
                raise_app_error("CHAT_NOT_FOUND")
            if chat.is_archived:
                from atrium.api.errors import raise_app_error
                raise_app_error("CHAT_ARCHIVED")
            if chat.message_count >= settings.max_messages_per_chat:
                from atrium.api.errors import raise_app_error
                raise_app_error("MAX_MESSAGES_REACHED")

            result = await _chat_service.process_message(
                session, chat, user.id, body.content, body.model,
                body.temperature, body.max_tokens, body.stream,
            )

        return {
            "data": {
                "message_id": result["assistant_message_id"],
                "stream_url": f"/chats/{chat_id}/messages/{result['assistant_message_id']}/stream",
                "status": "pending",
            }
        }


async def _sse_generator(request: Request, chat_id: str, message_id: str, user_id: str):
    import asyncio
    idle_timer_task = None
    upstream_resp = None

    async def send_heartbeat():
        while True:
            await asyncio.sleep(15)
            yield "event: heartbeat\ndata: {}\n\n"

    try:
        async with async_session_factory() as session:
            result = await session.execute(
                select(MessageModel).where(
                    MessageModel.id == message_id, MessageModel.chat_id == chat_id
                )
            )
            msg = result.scalar_one_or_none()
            if not msg:
                yield "event: error\ndata: {\"code\": \"STREAM_NOT_FOUND\", \"message\": \"Message not found\"}\n\n"
                return

            msg.status = "streaming"
            await session.commit()

            chat_result = await session.execute(
                select(ChatModel).where(ChatModel.id == chat_id)
            )
            chat = chat_result.scalar_one()

            provider = get_llm_provider(chat.model)

            system_prompt = None
            if chat.system_prompt:
                sp_result = await session.execute(
                    select(MessageModel).where(MessageModel.id == chat.system_prompt_id)
                )
                sp = sp_result.scalar_one_or_none()

            all_messages = []
            msgs_result = await session.execute(
                select(MessageModel).where(MessageModel.chat_id == chat_id).order_by(MessageModel.created_at.asc())
            )
            for m in msgs_result.scalars():
                if m.id == message_id:
                    continue
                all_messages.append(m)

        full_content = ""
        total_completion_tokens = 0

        llm_messages = [{"role": m.role, "content": m.content} for m in all_messages]
        if system_prompt:
            llm_messages.insert(0, {"role": "system", "content": system_prompt.content if hasattr(system_prompt, 'content') else system_prompt})

        cb = CircuitBreaker(name=f"llm:{chat.model}", failure_threshold=settings.cb_failure_threshold,
                            recovery_timeout_s=settings.cb_recovery_timeout_s,
                            half_open_max_calls=settings.cb_half_open_max_calls)

        try:
            async for chunk in cb.call(provider.stream_chat, llm_messages, model=chat.model):
                if await request.is_disconnected():
                    break
                if chunk.content:
                    full_content += chunk.content
                    yield f"event: token\ndata: {json.dumps({'token': chunk.content, 'index': chunk.index})}\n\n"
                if chunk.usage:
                    total_completion_tokens = chunk.usage.completion_tokens
                    yield f"event: usage\ndata: {json.dumps({'prompt_tokens': chunk.usage.prompt_tokens, 'completion_tokens': chunk.usage.completion_tokens})}\n\n"

            yield f"event: done\ndata: {json.dumps({'total_tokens': total_completion_tokens + sum(len(m.get('content', '')) for m in llm_messages), 'finish_reason': 'stop'})}\n\n"

            async with async_session_factory() as session:
                async with session.begin():
                    result = await session.execute(select(MessageModel).where(MessageModel.id == message_id))
                    final_msg = result.scalar_one_or_none()
                    if final_msg:
                        final_msg.status = "completed"
                        final_msg.content = full_content
                        final_msg.token_count = total_completion_tokens
                        final_msg.completed_at = datetime.now(timezone.utc)

        except Exception as e:
            yield f"event: error\ndata: {json.dumps({'code': 'LLM_UPSTREAM_ERROR', 'message': str(e)})}\n\n"
            async with async_session_factory() as session:
                async with session.begin():
                    result = await session.execute(select(MessageModel).where(MessageModel.id == message_id))
                    err_msg = result.scalar_one_or_none()
                    if err_msg:
                        err_msg.status = "error"
                        err_msg.error = str(e)
                        err_msg.completed_at = datetime.now(timezone.utc)

    except asyncio.CancelledError:
        yield "event: cancelled\ndata: {}\n\n"
        async with async_session_factory() as session:
            async with session.begin():
                result = await session.execute(select(MessageModel).where(MessageModel.id == message_id))
                cancel_msg = result.scalar_one_or_none()
                if cancel_msg:
                    cancel_msg.status = "cancelled"
                    cancel_msg.completed_at = datetime.now(timezone.utc)


@router.get("/{chat_id}/messages/{message_id}/stream")
async def stream_message(chat_id: str, message_id: str, request: Request):
    user = await get_current_user(request)
    async with async_session_factory() as session:
        result = await session.execute(
            select(ChatModel).where(ChatModel.id == chat_id, ChatModel.user_id == user.id)
        )
        if not result.scalar_one_or_none():
            from atrium.api.errors import raise_app_error
            raise_app_error("CHAT_NOT_FOUND")

    return StreamingResponse(
        _sse_generator(request, chat_id, message_id, user.id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


@router.post("/{chat_id}/messages/{message_id}/cancel")
async def cancel_message(chat_id: str, message_id: str, request: Request):
    user = await get_current_user(request)
    task = _STREAM_REGISTRY.pop(message_id, None)
    if task:
        task.cancel()
        return {"data": {"status": "cancelled"}}
    from atrium.api.errors import raise_app_error
    raise_app_error("STREAM_NOT_FOUND")
