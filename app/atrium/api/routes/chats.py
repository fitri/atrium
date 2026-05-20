from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Request, Query
from sqlalchemy import select, func, and_
from atrium.config import settings
from atrium.db.session import async_session_factory
from atrium.db.models import ChatModel
from atrium.schemas.chat import ChatCreateRequest, ChatUpdateRequest, ChatResponse
from atrium.api.deps import get_current_user
import structlog

logger = structlog.get_logger()
router = APIRouter(prefix="/chats", tags=["chats"])


@router.get("")
async def list_chats(
    cursor: str | None = Query(None),
    limit: int = Query(20, ge=1, le=100),
    archived: bool = Query(False),
    request: Request = None,
):
    user = await get_current_user(request)
    async with async_session_factory() as session:
        conditions = [ChatModel.user_id == user.id]
        if archived:
            conditions.append(ChatModel.archived_at.isnot(None))
        else:
            conditions.append(ChatModel.archived_at.is_(None))
        query = select(ChatModel).where(and_(*conditions)).order_by(ChatModel.updated_at.desc()).limit(limit + 1)
        result = await session.execute(query)
        chats = result.scalars().all()
        has_more = len(chats) > limit
        items = chats[:limit]
        return {
            "data": [
                {
                    "id": c.id, "user_id": c.user_id, "title": c.title, "model": c.model,
                    "system_prompt_id": c.system_prompt_id,
                    "created_at": c.created_at.isoformat(), "updated_at": c.updated_at.isoformat(),
                    "archived_at": c.archived_at.isoformat() if c.archived_at else None,
                    "message_count": c.message_count, "token_total": c.token_total,
                }
                for c in items
            ],
            "pagination": {
                "cursor": items[-1].updated_at.isoformat() if items else None,
                "has_more": has_more, "count": len(items),
            },
        }


@router.post("", status_code=201)
async def create_chat(body: ChatCreateRequest, request: Request):
    user = await get_current_user(request)
    async with async_session_factory() as session:
        async with session.begin():
            # Check max chats
            result = await session.execute(
                select(func.count(ChatModel.id)).where(
                    ChatModel.user_id == user.id, ChatModel.archived_at.is_(None)
                )
            )
            active_count = result.scalar()
            if active_count >= settings.max_chats_per_user:
                from atrium.api.errors import raise_app_error
                raise_app_error("MAX_CHATS_REACHED")

            chat = ChatModel(
                user_id=user.id, title=body.title, model=body.model,
                system_prompt_id=body.system_prompt_id,
            )
            session.add(chat)
            await session.flush()
            return {"data": {
                "id": chat.id, "user_id": chat.user_id, "title": chat.title,
                "model": chat.model, "system_prompt_id": chat.system_prompt_id,
                "created_at": chat.created_at.isoformat(), "updated_at": chat.updated_at.isoformat(),
                "archived_at": None, "message_count": 0, "token_total": 0,
            }}


@router.get("/{chat_id}")
async def get_chat(chat_id: str, request: Request):
    user = await get_current_user(request)
    async with async_session_factory() as session:
        result = await session.execute(
            select(ChatModel).where(ChatModel.id == chat_id, ChatModel.user_id == user.id)
        )
        chat = result.scalar_one_or_none()
        if not chat:
            from atrium.api.errors import raise_app_error
            raise_app_error("CHAT_NOT_FOUND")
        return {"data": {
            "id": chat.id, "user_id": chat.user_id, "title": chat.title, "model": chat.model,
            "system_prompt_id": chat.system_prompt_id,
            "created_at": chat.created_at.isoformat(), "updated_at": chat.updated_at.isoformat(),
            "archived_at": chat.archived_at.isoformat() if chat.archived_at else None,
            "message_count": chat.message_count, "token_total": chat.token_total,
        }}


@router.patch("/{chat_id}")
async def update_chat(chat_id: str, body: ChatUpdateRequest, request: Request):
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
            if body.title is not None:
                chat.title = body.title
            if body.system_prompt_id is not None:
                chat.system_prompt_id = body.system_prompt_id
            chat.updated_at = datetime.now(timezone.utc)
            return {"data": {
                "id": chat.id, "user_id": chat.user_id, "title": chat.title, "model": chat.model,
                "system_prompt_id": chat.system_prompt_id,
                "created_at": chat.created_at.isoformat(), "updated_at": chat.updated_at.isoformat(),
                "archived_at": chat.archived_at.isoformat() if chat.archived_at else None,
                "message_count": chat.message_count, "token_total": chat.token_total,
            }}


@router.delete("/{chat_id}")
async def archive_chat(chat_id: str, request: Request):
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
            chat.archived_at = datetime.now(timezone.utc)
            return {"data": {"status": "archived"}}
