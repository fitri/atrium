import hashlib
import hmac
import uuid
from datetime import datetime, timezone, timedelta
import jwt
from atrium.config import settings


def create_access_token(user_id: str, role: str) -> str:
    payload = {
        "sub": user_id, "role": role, "typ": "access", "jti": str(uuid.uuid4()),
        "iat": datetime.now(timezone.utc),
        "exp": datetime.now(timezone.utc) + timedelta(minutes=settings.jwt_access_expire_minutes),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def create_refresh_token(user_id: str) -> str:
    return str(uuid.uuid4())


def verify_access_token(token: str) -> dict:
    return jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_csrf_token() -> str:
    raw = str(uuid.uuid4())
    sig = hmac.new(settings.csrf_secret.encode(), raw.encode(), hashlib.sha256).hexdigest()
    return f"{raw}.{sig}"


def verify_csrf_token(token: str) -> bool:
    try:
        raw, sig = token.rsplit(".", 1)
        expected = hmac.new(settings.csrf_secret.encode(), raw.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, expected)
    except Exception:
        return False
