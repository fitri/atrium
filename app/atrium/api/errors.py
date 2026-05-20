from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse


class AppError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400, details: dict | None = None):
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}


ERROR_MAP = {
    "AUTH_REQUIRED": (401, "Authentication required"),
    "AUTH_INVALID": (401, "Token expired or invalid"),
    "AUTH_FORBIDDEN": (403, "Insufficient role"),
    "AUTH_CSRF_MISMATCH": (403, "CSRF token invalid"),
    "RATE_LIMITED": (429, "Too many requests"),
    "IDEMPOTENCY_CONFLICT": (409, "Idempotency key conflict"),
    "VALIDATION_ERROR": (422, "Request body validation failed"),
    "NOT_FOUND": (404, "Resource not found"),
    "CHAT_NOT_FOUND": (404, "Chat does not exist or not owned"),
    "MESSAGE_NOT_FOUND": (404, "Message not found"),
    "CHAT_ARCHIVED": (400, "Chat is archived, cannot modify"),
    "MAX_CHATS_REACHED": (400, "Maximum chats reached"),
    "MAX_MESSAGES_REACHED": (400, "Chat message limit reached"),
    "PROMPT_IN_USE": (409, "Cannot delete system prompt used by active chat"),
    "LLM_TIMEOUT": (504, "LLM request timed out"),
    "LLM_UPSTREAM_ERROR": (502, "LLM upstream returned error"),
    "LLM_CONTENT_FILTERED": (400, "Content blocked by safety filter"),
    "LLM_TOKEN_LIMIT": (400, "Request exceeds model token limit"),
    "LLM_PROVIDER_UNAVAILABLE": (503, "Provider not configured or connection failed"),
    "CIRCUIT_OPEN": (503, "Circuit breaker is open, try later"),
    "STREAM_NOT_FOUND": (404, "SSE stream expired or never started"),
    "STREAM_ALREADY_CANCELLED": (409, "Stream already cancelled"),
    "INTERNAL_ERROR": (500, "Unexpected server error"),
}


def raise_app_error(code: str, details: dict | None = None):
    status, message = ERROR_MAP.get(code, (500, "Unknown error"))
    raise HTTPException(
        status_code=status,
        detail={"code": code, "message": message, "details": details or {}, "trace_id": ""},
    )
