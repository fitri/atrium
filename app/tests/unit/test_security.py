import pytest
from atrium.core.security import (
    create_access_token, create_refresh_token, verify_access_token,
    hash_token, create_csrf_token, verify_csrf_token,
)
from atrium.config import settings
import jwt


class TestJWT:
    def test_create_and_verify_access_token(self):
        token = create_access_token("user-123", "user")
        claims = verify_access_token(token)
        assert claims["sub"] == "user-123"
        assert claims["role"] == "user"
        assert claims["typ"] == "access"

    def test_expired_token(self):
        from datetime import datetime, timezone, timedelta
        payload = {
            "sub": "user-123", "role": "user", "typ": "access", "jti": "test",
            "iat": datetime.now(timezone.utc) - timedelta(hours=1),
            "exp": datetime.now(timezone.utc) - timedelta(minutes=1),
        }
        token = jwt.encode(payload, "shortsecret", algorithm="HS256")
        with pytest.raises(jwt.ExpiredSignatureError):
            verify_access_token(token)

    def test_invalid_token(self):
        with pytest.raises(jwt.InvalidTokenError):
            verify_access_token("invalid.token.here")


class TestCSRF:
    def test_create_and_verify(self, monkeypatch):
        monkeypatch.setattr(settings, "csrf_secret", "test-csrf-secret-32-chars-minimum!")
        token = create_csrf_token()
        assert "." in token
        assert verify_csrf_token(token) is True

    def test_verify_invalid(self, monkeypatch):
        monkeypatch.setattr(settings, "csrf_secret", "test-csrf-secret-32-chars-minimum!")
        assert verify_csrf_token("invalid.token") is False

    def test_verify_tampered(self, monkeypatch):
        monkeypatch.setattr(settings, "csrf_secret", "test-csrf-secret-32-chars-minimum!")
        token = create_csrf_token()
        tampered = token[:-1] + ("a" if token[-1] != "a" else "b")
        assert verify_csrf_token(tampered) is False


class TestHashToken:
    def test_hash_token(self):
        token = "refresh-token-123"
        h = hash_token(token)
        assert len(h) == 64  # SHA256 hex
        assert hash_token(token) == h

    def test_different_tokens(self):
        assert hash_token("a") != hash_token("b")
