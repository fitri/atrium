from pydantic import BaseModel, Field


class ChatCreateRequest(BaseModel):
    title: str = "New Chat"
    model: str = "deepseek-chat"
    system_prompt_id: str | None = None


class ChatUpdateRequest(BaseModel):
    title: str | None = None
    system_prompt_id: str | None = None


class ChatResponse(BaseModel):
    id: str
    user_id: str
    title: str
    model: str
    system_prompt_id: str | None = None
    created_at: str
    updated_at: str
    archived_at: str | None = None
    message_count: int
    token_total: int
