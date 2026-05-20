from datetime import datetime, timezone
from fastapi import APIRouter, Request, HTTPException
from sqlalchemy import select
import structlog

from atrium.db.session import async_session_factory
from atrium.db.models import SystemPromptModel, ChatModel
from atrium.schemas.system_prompt import SystemPromptCreate, SystemPromptUpdate, SystemPromptResponse
from atrium.api.deps import get_current_user

logger = structlog.get_logger()
router = APIRouter(prefix="/system-prompts", tags=["system-prompts"])


@router.get("")
async def list_prompts(request: Request):
    user = await get_current_user(request)
    async with async_session_factory() as session:
        result = await session.execute(
            select(SystemPromptModel).where(SystemPromptModel.user_id == user.id)
            .order_by(SystemPromptModel.created_at.desc())
        )
        prompts = result.scalars().all()
        return {
            "data": [
                {
                    "id": p.id, "user_id": p.user_id, "name": p.name,
                    "content": p.content, "is_default": p.is_default,
                    "created_at": p.created_at.isoformat(),
                    "updated_at": p.updated_at.isoformat(),
                }
                for p in prompts
            ]
        }


@router.post("", status_code=201)
async def create_prompt(body: SystemPromptCreate, request: Request):
    user = await get_current_user(request)
    async with async_session_factory() as session:
        async with session.begin():
            if body.is_default:
                existing = await session.execute(
                    select(SystemPromptModel).where(
                        SystemPromptModel.user_id == user.id,
                        SystemPromptModel.is_default == True,
                    )
                )
                for p in existing.scalars():
                    p.is_default = False

            prompt = SystemPromptModel(
                user_id=user.id, name=body.name, content=body.content,
                is_default=body.is_default,
            )
            session.add(prompt)
            await session.flush()
            return {
                "data": {
                    "id": prompt.id, "user_id": prompt.user_id, "name": prompt.name,
                    "content": prompt.content, "is_default": prompt.is_default,
                    "created_at": prompt.created_at.isoformat(),
                    "updated_at": prompt.updated_at.isoformat(),
                }
            }


@router.get("/{prompt_id}")
async def get_prompt(prompt_id: str, request: Request):
    user = await get_current_user(request)
    async with async_session_factory() as session:
        result = await session.execute(
            select(SystemPromptModel).where(
                SystemPromptModel.id == prompt_id,
                SystemPromptModel.user_id == user.id,
            )
        )
        prompt = result.scalar_one_or_none()
        if not prompt:
            from atrium.api.errors import raise_app_error
            raise_app_error("NOT_FOUND")
        return {
            "data": {
                "id": prompt.id, "user_id": prompt.user_id, "name": prompt.name,
                "content": prompt.content, "is_default": prompt.is_default,
                "created_at": prompt.created_at.isoformat(),
                "updated_at": prompt.updated_at.isoformat(),
            }
        }


@router.patch("/{prompt_id}")
async def update_prompt(prompt_id: str, body: SystemPromptUpdate, request: Request):
    user = await get_current_user(request)
    async with async_session_factory() as session:
        async with session.begin():
            result = await session.execute(
                select(SystemPromptModel).where(
                    SystemPromptModel.id == prompt_id,
                    SystemPromptModel.user_id == user.id,
                )
            )
            prompt = result.scalar_one_or_none()
            if not prompt:
                from atrium.api.errors import raise_app_error
                raise_app_error("NOT_FOUND")

            if body.name is not None:
                prompt.name = body.name
            if body.content is not None:
                prompt.content = body.content
            if body.is_default is not None:
                if body.is_default:
                    existing = await session.execute(
                        select(SystemPromptModel).where(
                            SystemPromptModel.user_id == user.id,
                            SystemPromptModel.is_default == True,
                        )
                    )
                    for p in existing.scalars():
                        p.is_default = False
                prompt.is_default = body.is_default

            prompt.updated_at = datetime.now(timezone.utc)
            await session.flush()
            return {
                "data": {
                    "id": prompt.id, "user_id": prompt.user_id, "name": prompt.name,
                    "content": prompt.content, "is_default": prompt.is_default,
                    "created_at": prompt.created_at.isoformat(),
                    "updated_at": prompt.updated_at.isoformat(),
                }
            }


@router.delete("/{prompt_id}")
async def delete_prompt(prompt_id: str, request: Request):
    user = await get_current_user(request)
    async with async_session_factory() as session:
        async with session.begin():
            result = await session.execute(
                select(SystemPromptModel).where(
                    SystemPromptModel.id == prompt_id,
                    SystemPromptModel.user_id == user.id,
                )
            )
            prompt = result.scalar_one_or_none()
            if not prompt:
                from atrium.api.errors import raise_app_error
                raise_app_error("NOT_FOUND")

            active_chat = await session.execute(
                select(ChatModel).where(
                    ChatModel.system_prompt_id == prompt_id,
                    ChatModel.archived_at.is_(None),
                )
            )
            if active_chat.scalar_one_or_none():
                from atrium.api.errors import raise_app_error
                raise_app_error("PROMPT_IN_USE")

            await session.delete(prompt)
            return {"data": {"status": "deleted"}}
