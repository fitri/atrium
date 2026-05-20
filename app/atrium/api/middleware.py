import hmac
import jwt
from uuid import uuid4
from fastapi import Request, HTTPException
import structlog
from atrium.core.security import verify_access_token, verify_csrf_token

CSRF_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
PUBLIC_PREFIXES = ("/healthz", "/readyz", "/version", "/auth/login", "/auth/callback", "/auth/refresh", "/metrics")


async def auth_middleware(request: Request, call_next):
    if any(request.url.path.startswith(p) for p in PUBLIC_PREFIXES):
        return await call_next(request)

    access_token = request.cookies.get("access_token")
    if not access_token:
        raise HTTPException(401, detail="Authentication required")

    try:
        claims = verify_access_token(access_token)
    except jwt.ExpiredSignatureError:
        raise HTTPException(401, detail="Token expired")
    except jwt.InvalidTokenError:
        raise HTTPException(401, detail="Invalid token")

    request.state.user_id = claims["sub"]
    request.state.user_role = claims["role"]

    if request.method in CSRF_METHODS:
        csrf_header = request.headers.get("X-CSRF-Token")
        csrf_cookie = request.cookies.get("csrf_token")
        if not csrf_header or not csrf_cookie:
            raise HTTPException(403, detail="CSRF token missing")
        if not hmac.compare_digest(csrf_header, csrf_cookie):
            raise HTTPException(403, detail="CSRF token mismatch")
        if not verify_csrf_token(csrf_header):
            raise HTTPException(403, detail="Invalid CSRF token")

    return await call_next(request)


async def trace_id_middleware(request: Request, call_next):
    trace_id = request.headers.get("X-Request-ID", str(uuid4()))
    structlog.contextvars.bind_contextvars(trace_id=trace_id)
    request.state.trace_id = trace_id
    response = await call_next(request)
    response.headers["X-Request-ID"] = trace_id
    structlog.contextvars.unbind_contextvars("trace_id")
    return response
