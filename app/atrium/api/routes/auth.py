import hashlib
import uuid
from datetime import datetime, timezone, timedelta
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse, JSONResponse
from sqlalchemy import select
import structlog

from atrium.config import settings
from atrium.core.security import (
    create_access_token, create_refresh_token, verify_access_token, hash_token,
    create_csrf_token, verify_csrf_token,
)
from atrium.db.session import async_session_factory
from atrium.db.models import UserModel, OAuthAccountModel, RefreshTokenModel
from atrium.oauth.google import GoogleOAuth
from atrium.oauth.github import GitHubOAuth

logger = structlog.get_logger()
router = APIRouter(prefix="/auth", tags=["auth"])


def _get_provider(provider: str):
    if provider == "google":
        if not settings.google_client_id or not settings.google_client_secret:
            raise HTTPException(400, detail="Google OAuth not configured")
        return GoogleOAuth(settings.google_client_id, settings.google_client_secret)
    elif provider == "github":
        if not settings.github_client_id or not settings.github_client_secret:
            raise HTTPException(400, detail="GitHub OAuth not configured")
        return GitHubOAuth(settings.github_client_id, settings.github_client_secret)
    raise HTTPException(400, detail=f"Unknown provider: {provider}")


def _set_auth_cookies(response: Response, user_id: str, role: str):
    access_token = create_access_token(user_id, role)
    refresh_token_raw = create_refresh_token(user_id)
    csrf_token = create_csrf_token()

    response.set_cookie(
        key="access_token", value=access_token,
        httponly=True, secure=settings.auth_cookie_secure, samesite="lax",
        max_age=settings.jwt_access_expire_minutes * 60, path="/",
        domain=settings.auth_session_cookie_domain or None,
    )
    response.set_cookie(
        key="refresh_token", value=refresh_token_raw,
        httponly=True, secure=settings.auth_cookie_secure, samesite="lax",
        max_age=settings.jwt_refresh_expire_days * 86400, path="/",
        domain=settings.auth_session_cookie_domain or None,
    )
    response.set_cookie(
        key="csrf_token", value=csrf_token,
        httponly=False, secure=settings.auth_cookie_secure, samesite="lax",
        max_age=settings.jwt_access_expire_minutes * 60, path="/",
        domain=settings.auth_session_cookie_domain or None,
    )
    return refresh_token_raw, csrf_token


@router.get("/login/{provider}")
async def login(provider: str):
    oauth = _get_provider(provider)
    state = hashlib.sha256(uuid.uuid4().hex.encode()).hexdigest()
    code_verifier = uuid.uuid4().hex + uuid.uuid4().hex
    auth_url = oauth.get_authorization_url(
        redirect_uri=getattr(settings, f"{provider}_redirect_uri"),
        state=state, code_verifier=code_verifier,
    )
    response = RedirectResponse(url=auth_url)
    response.set_cookie("oauth_state", state, httponly=True, secure=settings.auth_cookie_secure,
                        samesite="lax", max_age=600, path="/")
    response.set_cookie("oauth_code_verifier", code_verifier, httponly=True, secure=settings.auth_cookie_secure,
                        samesite="lax", max_age=600, path="/")
    return response


@router.get("/callback/{provider}")
async def callback(provider: str, code: str, state: str, request: Request):
    oauth = _get_provider(provider)
    stored_state = request.cookies.get("oauth_state")
    code_verifier = request.cookies.get("oauth_code_verifier")
    if not stored_state or state != stored_state:
        raise HTTPException(400, detail="Invalid state")

    token_data = await oauth.exchange_code(
        code=code,
        redirect_uri=getattr(settings, f"{provider}_redirect_uri"),
        code_verifier=code_verifier or "",
    )
    user_info = await oauth.get_user_info(token_data["access_token"])

    async with async_session_factory() as session:
        async with session.begin():
            result = await session.execute(
                select(OAuthAccountModel).where(
                    OAuthAccountModel.provider == provider,
                    OAuthAccountModel.provider_subject == user_info.provider_subject,
                )
            )
            oauth_account = result.scalar_one_or_none()

            if oauth_account:
                user = await session.get(UserModel, oauth_account.user_id)
                user.last_login_at = datetime.now(timezone.utc)
            else:
                user = UserModel(
                    email=user_info.email, display_name=user_info.display_name,
                    avatar_url=user_info.avatar_url,
                    role="admin" if user_info.email in settings.admin_default_emails else "user",
                    last_login_at=datetime.now(timezone.utc),
                )
                session.add(user)
                await session.flush()
                oauth_account = OAuthAccountModel(
                    user_id=user.id, provider=provider,
                    provider_subject=user_info.provider_subject,
                    provider_email=user_info.email,
                )
                session.add(oauth_account)

            refresh_token_raw, _ = _set_auth_cookies(Response(), user.id, user.role)
            token_hash = hash_token(refresh_token_raw)
            rt = RefreshTokenModel(
                user_id=user.id, token_hash=token_hash,
                expires_at=datetime.now(timezone.utc) + timedelta(days=settings.jwt_refresh_expire_days),
            )
            session.add(rt)

    redirect_uri = settings.cors_origins[0] if settings.cors_origins and settings.cors_origins[0] != "*" else "/"
    response = RedirectResponse(url=redirect_uri)
    _set_auth_cookies(response, user.id, user.role)
    response.delete_cookie("oauth_state")
    response.delete_cookie("oauth_code_verifier")
    return response


@router.post("/logout")
async def logout(request: Request):
    refresh_token = request.cookies.get("refresh_token")
    response = Response(status_code=204)
    response.delete_cookie("access_token")
    response.delete_cookie("refresh_token")
    response.delete_cookie("csrf_token")

    if refresh_token:
        token_hash = hash_token(refresh_token)
        async with async_session_factory() as session:
            async with session.begin():
                result = await session.execute(
                    select(RefreshTokenModel).where(
                        RefreshTokenModel.token_hash == token_hash, RefreshTokenModel.revoked == False,
                    )
                )
                rt = result.scalar_one_or_none()
                if rt:
                    rt.revoked = True
    return response


@router.post("/refresh")
async def refresh(request: Request):
    refresh_token = request.cookies.get("refresh_token")
    if not refresh_token:
        raise HTTPException(401, detail="Refresh token required")

    token_hash = hash_token(refresh_token)
    async with async_session_factory() as session:
        async with session.begin():
            result = await session.execute(
                select(RefreshTokenModel).where(
                    RefreshTokenModel.token_hash == token_hash,
                    RefreshTokenModel.revoked == False,
                    RefreshTokenModel.expires_at > datetime.now(timezone.utc),
                )
            )
            rt = result.scalar_one_or_none()
            if not rt:
                raise HTTPException(401, detail="Invalid refresh token")

            user = await session.get(UserModel, rt.user_id)
            rt.revoked = True

            new_refresh_raw = create_refresh_token(user.id)
            new_rt = RefreshTokenModel(
                user_id=user.id, token_hash=hash_token(new_refresh_raw),
                expires_at=datetime.now(timezone.utc) + timedelta(days=settings.jwt_refresh_expire_days),
            )
            session.add(new_rt)

    response = JSONResponse(content={"data": {"status": "ok"}})
    _set_auth_cookies(response, user.id, user.role)
    response.set_cookie("refresh_token", new_refresh_raw, httponly=True,
                        secure=settings.auth_cookie_secure, samesite="lax",
                        max_age=settings.jwt_refresh_expire_days * 86400, path="/")
    return response


@router.get("/me")
async def me(request: Request):
    from atrium.api.deps import get_current_user
    user = await get_current_user(request)
    return {
        "data": {
            "id": user.id, "email": user.email, "display_name": user.display_name,
            "avatar_url": user.avatar_url, "role": user.role,
            "created_at": user.created_at.isoformat(),
            "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
        }
    }
