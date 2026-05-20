from fastapi import Depends, HTTPException, Request
from atrium.db.models import UserModel
from sqlalchemy import select


async def get_current_user(request: Request) -> UserModel:
    from atrium.db.session import async_session_factory
    async with async_session_factory() as session:
        result = await session.execute(
            select(UserModel).where(UserModel.id == request.state.user_id))
        user = result.scalar_one_or_none()
        if not user or not user.is_active:
            raise HTTPException(404, detail="User not found")
        return user


def require_admin(user: UserModel = Depends(get_current_user)):
    if user.role != "admin":
        raise HTTPException(403, detail="Admin access required")
    return user
