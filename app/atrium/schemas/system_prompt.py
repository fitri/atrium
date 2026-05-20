from pydantic import BaseModel, Field


class SystemPromptCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    content: str = Field(min_length=1, max_length=20000)
    is_default: bool = False


class SystemPromptUpdate(BaseModel):
    name: str | None = None
    content: str | None = None
    is_default: bool | None = None


class SystemPromptResponse(BaseModel):
    id: str
    user_id: str
    name: str
    content: str
    is_default: bool
    created_at: str
    updated_at: str
