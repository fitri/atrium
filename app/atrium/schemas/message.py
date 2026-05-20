from pydantic import BaseModel, Field


class MessageSendRequest(BaseModel):
    content: str = Field(min_length=1, max_length=32000)
    model: str = "deepseek-chat"
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    max_tokens: int = Field(default=4096, ge=1, le=32768)
    stream: bool = True


class MessageSendResponse(BaseModel):
    message_id: str
    stream_url: str
    status: str


class MessageResponse(BaseModel):
    id: str
    chat_id: str
    role: str
    content: str
    token_count: int
    parent_id: str | None = None
    model: str | None = None
    status: str
    error: str | None = None
    created_at: str
    completed_at: str | None = None
