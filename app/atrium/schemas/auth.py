from pydantic import BaseModel


class UserResponse(BaseModel):
    id: str
    email: str
    display_name: str
    avatar_url: str | None = None
    role: str
    created_at: str
    last_login_at: str | None = None
