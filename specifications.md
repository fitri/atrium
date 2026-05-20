---
title: "Atrium — Full Implementation Specification v0.1.0"
slug: atrium-spec-v0
status: draft
target: "LLM implementers (model-agnostic)"
conventions: "RFC 2119 (MUST/SHOULD/MAY), POSIX paths, UTC ISO-8601 timestamps"
---

# Atrium — Complete Implementation Specification

## Glossary

| Term | Definition |
|------|-----------|
| Outbox Pattern | Writes events atomically with business data; a worker dispatches them asynchronously |
| Circuit Breaker | Fails fast when downstream is unhealthy; prevents cascading failures |
| Idempotency Key | Client-generated UUID sent as header; server caches response and replays on retry |
| SSE | Server-Sent Events — HTTP streaming protocol where server pushes `data:` lines |
| JWT | JSON Web Token — signed, stateless authentication token |
| OAuth | Delegated authentication via provider (Google, GitHub) |
| PKCE | Proof Key for Code Exchange — OAuth flow hardening |
| DLQ | Dead Letter Queue — storage for events that failed all retry attempts |
| Context Window | Token limit for a single LLM request |
| Token | Subword unit for LLM input/output billing |
| Slug | URL-safe identifier string |
| LRU | Least Recently Used — cache eviction strategy |
| RLS | Row-Level Security — database-enforced access control |

---

## 1. Executive Summary

Atrium is a **self-hosted, async AI chat backend** built on FastAPI that serves 1–20 users on a private server. It delivers chat completions via streaming SSE, authenticates users through OAuth (Google/GitHub), and enforces reliability through circuit breaking, idempotency, rate limiting, and the outbox pattern.

### Non-Goals (explicitly out of scope for v0.1.0)
- No enterprise SaaS multi-tenancy (org accounts, billing, quotas)
- No K8s manifests, Helm charts, Terraform
- No RAG, vector databases, embeddings
- No horizontal scaling beyond 2–3 replicas behind a reverse proxy
- No WebSocket transport (SSE only)
- No built-in admin UI (API-only; CLI admin tools included)

---

## 2. System Architecture

```
Client (browser / mobile)
    │
    ▼
Reverse Proxy (Caddy / nginx / Traefik — user provided)
    │
    ▼
╔══════════════════════════════════════════════╗
║                  FastAPI App                  ║
║                                               ║
║  Client Request                               ║
║      │                                        ║
║      ▼                                        ║
║  ┌──────────┐                                 ║
║  │   Auth    │  JWT in HttpOnly cookie         ║
║  │ (OAuth)   │  + CSRF double-submit token     ║
║  └────┬─────┘                                 ║
║       │                                        ║
║       ▼                                        ║
║  ┌──────────┐                                 ║
║  │  Rate     │  Token bucket per user+endpoint  ║
║  │ Limiter   │                                 ║
║  └────┬─────┘                                 ║
║       │                                        ║
║       ▼                                        ║
║  ┌──────────┐                                 ║
║  │   Cache   │  Per-user LLM response cache     ║
║  └────┬─────┘                                 ║
║       │                                        ║
║       ▼                                        ║
║  ┌──────────────┐                             ║
║  │   Circuit     │  Fails fast if LLM down     ║
║  │   Breaker     │                             ║
║  └────┬─────────┘                             ║
║       │                                        ║
║       ▼                                        ║
║  ┌──────────────┐                             ║
║  │  LLM Provider │  DeepSeek (default)         ║
║  │  (pluggable)  │  OpenAI-compat (Ollama etc) ║
║  └──────┬───────┘                             ║
║         │                                      ║
║         ▼                                      ║
║  ╔══════════════╗                             ║
║  ║  Database     ║  SQLite (default)           ║
║  ║  (SQLAlchemy) ║  or Postgres (via config)   ║
║  ╚══════╤═══════╝                             ║
║         │                                      ║
║         ▼                                      ║
║  ┌──────────────┐                             ║
║  │   Outbox      │  Events written in same     ║
║  │   Table       │  transaction as business    ║
║  └──────┬───────┘  data                        ║
║         │                                      ║
║         ▼                                      ║
║  ┌──────────────┐                             ║
║  │   Worker      │  Picks up events            ║
║  │ (asyncio)     │  Sends to Redis Streams     ║
║  └──────┬───────┘  (if configured)             ║
║         │            or handles inline          ║
║         ▼                                      ║
║  ┌──────────────┐                             ║
║  │   Event       │  In-process dispatcher      ║
║  │   Handlers    │  (observability hooks,      ║
║  └──────────────┘   future webhooks)           ║
║                                               ║
║  Response: SSE stream to client               ║
╚═══════════════════════════════════════════════╝
```

### Component Responsibility Matrix

| Component | Owns | Consumed by |
|-----------|------|-------------|
| `api/routes/auth.py` | OAuth login/callback/logout/refresh | Client, middleware |
| `api/routes/chats.py` | Chat CRUD, message send, SSE stream | Client |
| `services/chat_service.py` | Chat orchestration, context prep, LLM dispatch | Routes |
| `services/context_builder.py` | Message window assembly, summarization trigger | Chat service |
| `services/token_counter.py` | Token counting per message/chat | Context builder, LLM |
| `services/cache_service.py` | LLM response cache get/set/invalidate | Chat service |
| `reliability/circuit_breaker.py` | State machine, call wrapping | Chat service |
| `reliability/rate_limiter.py` | Token bucket check/decrement | Middleware |
| `reliability/idempotency.py` | Key storage, cached-response replay | Middleware |
| `outbox/worker.py` | Event polling, dispatch, DLQ | Background task |
| `outbox/model.py` | Event row definition | Chat service, worker |
| `llm/base.py` | Abstract provider interface | Chat service |
| `llm/deepseek.py` | DeepSeek HTTP client | Registry |
| `llm/openai_compat.py` | OpenAI-compatible HTTP client | Registry |
| `llm/registry.py` | Provider lookup by name | Chat service |
| `oauth/google.py` | Google OAuth flow | Auth routes |
| `oauth/github.py` | GitHub OAuth flow | Auth routes |
| `config.py` | Pydantic Settings from env | All components |
| `db/session.py` | Async session factory | All services |
| `db/models.py` | SQLAlchemy ORM definitions | All services |

### Data Flow: Send Chat Message

```
Client POST /chats/{id}/messages {content, idempotency_key}
  → Auth middleware verifies JWT, attaches user
  → Rate limiter checks token bucket ("chat:send:{user_id}")
  → Idempotency check: key exists? → return cached response
  → Chat service:
      1. SELECT chat WHERE id={id} AND user_id={user.id}
      2. ContextBuilder.build_context(chat, new_message) → messages[]
      3. TokenCounter.count(messages) → token_estimate
      4. CacheService.get(user_id, model, canonical_msgs) → hit? return cached SSE
      5. CircuitBreaker.call("deepseek-chat", deepseek_provider.chat, messages)
      6. In DB transaction:
         a. INSERT INTO messages (role=user, content, token_count)
         b. INSERT INTO outbox_events (type="message.created", payload)
      7. Stream LLM tokens via SSE to client
      8. On stream complete:
         a. UPDATE messages SET status=completed, token_count=total
         b. INSERT INTO outbox_events (type="message.completed", payload)
      9. On stream error:
         a. UPDATE messages SET status=error, error=msg
         b. INSERT INTO outbox_events (type="message.failed", payload)
  → SSE stream response
```

### Data Flow: Worker Tick (every N seconds)

```
Worker loop:
  1. BEGIN transaction
  2. SELECT * FROM outbox_events
     WHERE status='pending' AND available_at <= NOW()
     ORDER BY created_at
     LIMIT batch_size
     FOR UPDATE SKIP LOCKED
  3. For each event:
     a. Attempt dispatch (in-process handler or Redis Streams)
     b. Success → SET status='dispatched', dispatched_at=NOW()
     c. Failure → SET attempts+=1, last_error=msg, available_at=NOW()+backoff
        If attempts >= max_attempts → SET status='dead'
  4. COMMIT
```

### Data Flow: OAuth Login

```
Client GET /auth/login/google
  → Server: generate PKCE code_verifier, set in signed cookie
  → 302 redirect to Google OAuth URL (with code_challenge)

Client GET /auth/callback/google?code=...&state=...
  → Server: verify state cookie, exchange code for token
  → Fetch userinfo from Google
  → Upsert user (oauth_provider, oauth_subject)
  → Generate JWT access token (15min), refresh token (30 days)
  → Set HttpOnly cookies: access_token, refresh_token, csrf_token
  → 302 redirect to client app

Client POST /auth/refresh
  → Validate refresh token
  → Issue new access + refresh tokens
```

---

## 3. Technology Stack

| Layer | Technology | Version Constraint |
|-------|-----------|-------------------|
| Language | Python | `>=3.11,<3.14` |
| Web framework | FastAPI | `>=0.115,<1.0` |
| ASGI server | uvicorn | `>=0.30` |
| ORM | SQLAlchemy (async) | `>=2.0.30,<3.0` |
| Validation | Pydantic v2 | `>=2.6,<3.0` |
| SQLite driver | aiosqlite | `>=0.20` |
| PostgreSQL driver | asyncpg | `>=0.29` |
| HTTP client | httpx | `>=0.27,<1.0` |
| OAuth | authlib | `>=1.3` |
| Logging | structlog | `>=24.0` |
| JWT | PyJWT | `>=2.8` |
| CLI | typer | `>=0.12` |
| Optional Redis | redis-py | `>=5.0` |
| Testing | pytest, pytest-asyncio | `>=8.0` |
| Test DB | testcontainers | optional (integration) |

---

## 4. Configuration

### Environment Variables — Complete Specification

#### 4.1 App

| Variable | Type | Default | Required | Description |
|----------|------|---------|----------|-------------|
| `ATRIUM_APP_NAME` | str | `"Atrium"` | No | Application name in logs and meta endpoints |
| `ATRIUM_APP_VERSION` | str | `"0.1.0"` | No | Semver version string |
| `ATRIUM_DEBUG` | bool | `False` | No | Enable debug mode (detailed errors, reload) |
| `ATRIUM_LOG_LEVEL` | str | `"INFO"` | No | One of: DEBUG, INFO, WARNING, ERROR |
| `ATRIUM_HOST` | str | `"0.0.0.0"` | No | Bind address |
| `ATRIUM_PORT` | int | `8000` | No | Listen port |
| `ATRIUM_CORS_ORIGINS` | list[str] | `["*"]` | No | Comma-separated allowed origins |
| `ATRIUM_BEHIND_PROXY` | bool | `False` | No | Trust X-Forwarded-* headers |
| `ATRIUM_REQUEST_TIMEOUT_S` | int | `30` | No | General HTTP request timeout |

#### 4.2 Database

| Variable | Type | Default | Required | Description |
|----------|------|---------|----------|-------------|
| `ATRIUM_DB_DRIVER` | str | `"sqlite"` | No | `sqlite` or `postgresql` |
| `ATRIUM_DB_URL` | str | `""` | Overrides driver | Full connection URL; if set, ignores driver + host/port/name |
| `ATRIUM_DB_SQLITE_PATH` | str | `"./data/atrium.db"` | No | Path to SQLite file (relative to CWD) |
| `ATRIUM_DB_HOST` | str | `"localhost"` | Postgres only | PostgreSQL host |
| `ATRIUM_DB_PORT` | int | `5432` | Postgres only | PostgreSQL port |
| `ATRIUM_DB_NAME` | str | `"atrium"` | Postgres only | Database name |
| `ATRIUM_DB_USER` | str | `"atrium"` | Postgres only | Database user |
| `ATRIUM_DB_PASSWORD` | str | `""` | Postgres only | Database password |
| `ATRIUM_DB_POOL_SIZE` | int | `5` | Postgres only | Connection pool max size |
| `ATRIUM_DB_POOL_OVERFLOW` | int | `10` | Postgres only | Max overflow connections |
| `ATRIUM_DB_ECHO` | bool | `False` | No | Log all SQL statements |
| `ATRIUM_DB_AUTO_MIGRATE` | bool | `False` | No | Run alembic migrations on startup |

#### 4.3 Authentication (OAuth)

| Variable | Type | Default | Required | Description |
|----------|------|---------|----------|-------------|
| `ATRIUM_JWT_SECRET` | str | `""` | Yes (prod) | HMAC signing key; MUST be ≥32 chars in production |
| `ATRIUM_JWT_ALGORITHM` | str | `"HS256"` | No | JWT signing algorithm |
| `ATRIUM_JWT_ACCESS_EXPIRE_MINUTES` | int | `15` | No | Access token lifetime |
| `ATRIUM_JWT_REFRESH_EXPIRE_DAYS` | int | `30` | No | Refresh token lifetime |
| `ATRIUM_CSRF_SECRET` | str | `""` | Yes (prod) | Secret for CSRF token HMAC; MUST be ≥32 chars |
| `ATRIUM_GOOGLE_CLIENT_ID` | str | `""` | If Google OAuth | Google OAuth client ID |
| `ATRIUM_GOOGLE_CLIENT_SECRET` | str | `""` | If Google OAuth | Google OAuth client secret |
| `ATRIUM_GOOGLE_REDIRECT_URI` | str | `""` | If Google OAuth | Must match Google console setting |
| `ATRIUM_GITHUB_CLIENT_ID` | str | `""` | If GitHub OAuth | GitHub OAuth client ID |
| `ATRIUM_GITHUB_CLIENT_SECRET` | str | `""` | If GitHub OAuth | GitHub OAuth client secret |
| `ATRIUM_GITHUB_REDIRECT_URI` | str | `""` | If GitHub OAuth | Must match GitHub app setting |
| `ATRIUM_AUTH_SESSION_COOKIE_DOMAIN` | str | `""` | No | Cookie domain; empty = current domain |
| `ATRIUM_AUTH_COOKIE_SECURE` | bool | `True` | No | Set Secure flag on cookies (disable for localhost HTTP) |

#### 4.4 LLM Providers

| Variable | Type | Default | Required | Description |
|----------|------|---------|----------|-------------|
| `ATRIUM_LLM_PROVIDER` | str | `"deepseek"` | No | Active provider: `deepseek`, `openai_compat` |
| `ATRIUM_LLM_MODEL` | str | `"deepseek-chat"` | No | Default model name |
| `ATRIUM_LLM_TEMPERATURE` | float | `0.7` | No | Sampling temperature (0.0–2.0) |
| `ATRIUM_LLM_MAX_OUTPUT_TOKENS` | int | `4096` | No | Max tokens for LLM response |
| `ATRIUM_LLM_TIMEOUT_S` | int | `60` | No | LLM HTTP request timeout |
| `ATRIUM_LLM_STREAM_TIMEOUT_S` | int | `120` | No | Max idle time between SSE chunks |
| `ATRIUM_DEEPSEEK_API_KEY` | str | `""` | If deepseek | DeepSeek API key |
| `ATRIUM_DEEPSEEK_BASE_URL` | str | `"https://api.deepseek.com"` | No | DeepSeek API base URL |
| `ATRIUM_OPENAI_COMPAT_API_KEY` | str | `""` | If openai_compat | API key for compat provider |
| `ATRIUM_OPENAI_COMPAT_BASE_URL` | str | `"http://localhost:11434/v1"` | No | Base URL (defaults to Ollama) |
| `ATRIUM_LLM_FALLBACK_PROVIDER` | str | `""` | No | Fallback provider name if primary fails |

#### 4.5 Cache

| Variable | Type | Default | Required | Description |
|----------|------|---------|----------|-------------|
| `ATRIUM_CACHE_BACKEND` | str | `"memory"` | No | `memory` or `redis` |
| `ATRIUM_CACHE_TTL_S` | int | `3600` | No | Default cache TTL in seconds |
| `ATRIUM_CACHE_MAX_ENTRIES` | int | `1000` | No | Max entries for in-memory LRU |
| `ATRIUM_REDIS_URL` | str | `"redis://localhost:6379/0"` | If redis backend | Redis connection URL |

#### 4.6 Rate Limiting

| Variable | Type | Default | Required | Description |
|----------|------|---------|----------|-------------|
| `ATRIUM_RATE_LIMIT_BACKEND` | str | `"memory"` | No | `memory` or `redis` |
| `ATRIUM_RATE_LIMIT_CHAT_REQUESTS_PER_MINUTE` | int | `20` | No | Max chat messages per user per minute |
| `ATRIUM_RATE_LIMIT_CHAT_BURST` | int | `5` | No | Token bucket burst capacity for chat |
| `ATRIUM_RATE_LIMIT_AUTH_REQUESTS_PER_MINUTE` | int | `10` | No | Max auth requests per IP per minute |
| `ATRIUM_RATE_LIMIT_AUTH_BURST` | int | `3` | No | Token bucket burst for auth |

#### 4.7 Circuit Breaker

| Variable | Type | Default | Required | Description |
|----------|------|---------|----------|-------------|
| `ATRIUM_CB_BACKEND` | str | `"memory"` | No | `memory` or `redis` |
| `ATRIUM_CB_FAILURE_THRESHOLD` | int | `5` | No | Consecutive failures to open circuit |
| `ATRIUM_CB_RECOVERY_TIMEOUT_S` | int | `30` | No | Seconds before half-open attempt |
| `ATRIUM_CB_HALF_OPEN_MAX_CALLS` | int | `1` | No | Concurrent calls allowed in half-open |

#### 4.8 Outbox

| Variable | Type | Default | Required | Description |
|----------|------|---------|----------|-------------|
| `ATRIUM_OUTBOX_ENABLED` | bool | `True` | No | Enable outbox pattern |
| `ATRIUM_OUTBOX_POLL_INTERVAL_S` | float | `1.0` | No | Seconds between worker polls |
| `ATRIUM_OUTBOX_BATCH_SIZE` | int | `10` | No | Max events per worker tick |
| `ATRIUM_OUTBOX_MAX_RETRIES` | int | `5` | No | Max dispatch attempts before DLQ |
| `ATRIUM_OUTBOX_RETRY_BACKOFF_BASE_S` | float | `1.0` | No | Base seconds for exponential backoff |
| `ATRIUM_OUTBOX_RETRY_BACKOFF_MULTIPLIER` | float | `2.0` | No | Backoff multiplier per attempt |
| `ATRIUM_OUTBOX_EVENT_RETENTION_DAYS` | int | `7` | No | Days to retain dispatched/dead events |
| `ATRIUM_OUTBOX_REDIS_STREAM_ENABLED` | bool | `False` | No | Send dispatched events to Redis Streams |

#### 4.9 Redis (shared, used when any component's backend=redis)

| Variable | Type | Default | Required | Description |
|----------|------|---------|----------|-------------|
| `ATRIUM_REDIS_URL` | str | `"redis://localhost:6379/0"` | If any redis backend | Central Redis URL |

#### 4.10 Admin & Security

| Variable | Type | Default | Required | Description |
|----------|------|---------|----------|-------------|
| `ATRIUM_ADMIN_DEFAULT_EMAILS` | list[str] | `[]` | No | Emails auto-granted admin role on first login |
| `ATRIUM_MAX_MESSAGE_LENGTH_CHARS` | int | `32000` | No | Max user message content length |
| `ATRIUM_MAX_MESSAGES_PER_CHAT` | int | `500` | No | Max messages per chat before summarization enforced |
| `ATRIUM_MAX_CHATS_PER_USER` | int | `100` | No | Max active (non-archived) chats per user |
| `ATRIUM_METRICS_ENABLED` | bool | `False` | No | Expose /metrics endpoint (Prometheus) |
| `ATRIUM_AUDIT_LOG_ENABLED` | bool | `True` | No | Write audit log entries |


---

## 5. Pydantic Settings Class (reference signature)

```python
# atrium/config.py

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import Literal


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="ATRIUM_",
        env_nested_delimiter="__",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # App
    app_name: str = "Atrium"
    app_version: str = "0.1.0"
    debug: bool = False
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    host: str = "0.0.0.0"
    port: int = 8000
    cors_origins: list[str] = Field(default=["*"])
    behind_proxy: bool = False
    request_timeout_s: int = 30

    # DB
    db_driver: Literal["sqlite", "postgresql"] = "sqlite"
    db_url: str = ""
    db_sqlite_path: str = "./data/atrium.db"
    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "atrium"
    db_user: str = "atrium"
    db_password: str = ""
    db_pool_size: int = 5
    db_pool_overflow: int = 10
    db_echo: bool = False
    db_auto_migrate: bool = False

    # Auth
    jwt_secret: str = ""
    jwt_algorithm: str = "HS256"
    jwt_access_expire_minutes: int = 15
    jwt_refresh_expire_days: int = 30
    csrf_secret: str = ""
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = ""
    github_client_id: str = ""
    github_client_secret: str = ""
    github_redirect_uri: str = ""
    auth_session_cookie_domain: str = ""
    auth_cookie_secure: bool = True

    # LLM
    llm_provider: str = "deepseek"
    llm_model: str = "deepseek-chat"
    llm_temperature: float = 0.7
    llm_max_output_tokens: int = 4096
    llm_timeout_s: int = 60
    llm_stream_timeout_s: int = 120
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    openai_compat_api_key: str = ""
    openai_compat_base_url: str = "http://localhost:11434/v1"
    llm_fallback_provider: str = ""

    # Cache
    cache_backend: Literal["memory", "redis"] = "memory"
    cache_ttl_s: int = 3600
    cache_max_entries: int = 1000

    # Rate limit
    rate_limit_backend: Literal["memory", "redis"] = "memory"
    rate_limit_chat_requests_per_minute: int = 20
    rate_limit_chat_burst: int = 5
    rate_limit_auth_requests_per_minute: int = 10
    rate_limit_auth_burst: int = 3

    # Circuit breaker
    cb_backend: Literal["memory", "redis"] = "memory"
    cb_failure_threshold: int = 5
    cb_recovery_timeout_s: int = 30
    cb_half_open_max_calls: int = 1

    # Outbox
    outbox_enabled: bool = True
    outbox_poll_interval_s: float = 1.0
    outbox_batch_size: int = 10
    outbox_max_retries: int = 5
    outbox_retry_backoff_base_s: float = 1.0
    outbox_retry_backoff_multiplier: float = 2.0
    outbox_event_retention_days: int = 7
    outbox_redis_stream_enabled: bool = False

    # Redis
    redis_url: str = "redis://localhost:6379/0"

    # Admin
    admin_default_emails: list[str] = Field(default=[])
    max_message_length_chars: int = 32000
    max_messages_per_chat: int = 500
    max_chats_per_user: int = 100
    metrics_enabled: bool = False
    audit_log_enabled: bool = True

    @property
    def effective_db_url(self) -> str:
        if self.db_url:
            return self.db_url
        if self.db_driver == "sqlite":
            return f"sqlite+aiosqlite:///{self.db_sqlite_path}"
        return (
            f"postgresql+asyncpg://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
        )

    @property
    def jwt_secret_ok(self) -> bool:
        return len(self.jwt_secret) >= 32

    @property
    def csrf_secret_ok(self) -> bool:
        return len(self.csrf_secret) >= 32


settings = Settings()
```

### .env.example

```bash
# ---- Required in production ----
ATRIUM_JWT_SECRET=change-me-to-a-random-string-at-least-32-chars
ATRIUM_CSRF_SECRET=change-me-to-another-random-string-at-least-32-chars
ATRIUM_DEEPSEEK_API_KEY=sk-your-deepseek-key

# ---- OAuth (at least one provider) ----
ATRIUM_GOOGLE_CLIENT_ID=
ATRIUM_GOOGLE_CLIENT_SECRET=
ATRIUM_GOOGLE_REDIRECT_URI=http://localhost:8000/auth/callback/google

ATRIUM_GITHUB_CLIENT_ID=
ATRIUM_GITHUB_CLIENT_SECRET=
ATRIUM_GITHUB_REDIRECT_URI=http://localhost:8000/auth/callback/github

# ---- Database ----
ATRIUM_DB_DRIVER=sqlite
# ATRIUM_DB_URL=postgresql+asyncpg://atrium:password@localhost:5432/atrium

# ---- Admin ----
ATRIUM_ADMIN_DEFAULT_EMAILS=you@gmail.com

# ---- Optional ----
# ATRIUM_REDIS_URL=redis://localhost:6379/0
# ATRIUM_CACHE_BACKEND=memory
# ATRIUM_METRICS_ENABLED=false
```

---

## 6. Database Models

### 6.1 Schema Reference (SQLAlchemy ORM)

```python
# atrium/db/models.py

import uuid
from datetime import datetime, timezone
from sqlalchemy import (
    Column, String, Integer, Float, Boolean, DateTime, Text,
    JSON, ForeignKey, Index, Enum as SAEnum, UniqueConstraint
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.dialects import sqlite


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


# ---- Users ----

class UserModel(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    avatar_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    role: Mapped[str] = mapped_column(String(20), default="user", nullable=False)  # user | admin
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    oauth_accounts = relationship("OAuthAccountModel", back_populates="user", lazy="selectin")
    chats = relationship("ChatModel", back_populates="user", lazy="selectin")
    refresh_tokens = relationship("RefreshTokenModel", back_populates="user", lazy="selectin")

    __table_args__ = (
        Index("ix_users_role", "role"),
    )


# ---- OAuth Accounts ----

class OAuthAccountModel(Base):
    __tablename__ = "oauth_accounts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(20), nullable=False)  # google | github
    provider_subject: Mapped[str] = mapped_column(String(255), nullable=False)
    provider_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    user = relationship("UserModel", back_populates="oauth_accounts")

    __table_args__ = (
        UniqueConstraint("provider", "provider_subject", name="uq_oauth_provider_subject"),
        Index("ix_oauth_lookup", "provider", "provider_subject"),
    )


# ---- Refresh Tokens ----

class RefreshTokenModel(Base):
    __tablename__ = "refresh_tokens"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(256), unique=True, nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    user = relationship("UserModel", back_populates="refresh_tokens")


# ---- Chats ----

class ChatModel(Base):
    __tablename__ = "chats"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), default="New Chat", nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)  # e.g. "deepseek-chat"
    system_prompt_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("system_prompts.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    message_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    token_total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    user = relationship("UserModel", back_populates="chats")
    messages = relationship("MessageModel", back_populates="chat", lazy="selectin", order_by="MessageModel.created_at")
    system_prompt = relationship("SystemPromptModel", back_populates="chats", lazy="selectin")

    __table_args__ = (
        Index("ix_chats_user_updated", "user_id", "updated_at"),
    )

    @property
    def is_archived(self) -> bool:
        return self.archived_at is not None


# ---- Messages ----

class MessageModel(Base):
    __tablename__ = "messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    chat_id: Mapped[str] = mapped_column(String(36), ForeignKey("chats.id", ondelete="CASCADE"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False)  # user | assistant | system | tool
    content: Mapped[str] = mapped_column(Text, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    parent_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("messages.id", ondelete="SET NULL"), nullable=True)
    model: Mapped[str | None] = mapped_column(String(100), nullable=True)  # model used when role=assistant
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)  # pending | streaming | completed | error | cancelled
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    chat = relationship("ChatModel", back_populates="messages")
    parent = relationship("MessageModel", remote_side=[id])

    __table_args__ = (
        Index("ix_messages_chat_created", "chat_id", "created_at"),
    )


# ---- System Prompts ----

class SystemPromptModel(Base):
    __tablename__ = "system_prompts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    chats = relationship("ChatModel", back_populates="system_prompt")

    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_user_prompt_name"),
    )


# ---- Outbox Events ----

class OutboxEventModel(Base):
    __tablename__ = "outbox_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    aggregate_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    aggregate_id: Mapped[str] = mapped_column(String(36), nullable=False)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_outbox_poll", "status", "available_at", "created_at"),
    )


# ---- Idempotency Keys ----

class IdempotencyKeyModel(Base):
    __tablename__ = "idempotency_keys"

    key: Mapped[str] = mapped_column(String(200), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    request_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    response_json: Mapped[str] = mapped_column(Text, nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)


# ---- Audit Log ----

class AuditLogModel(Base):
    __tablename__ = "audit_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(50), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(36), nullable=False)
    metadata_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(45), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)

    __table_args__ = (
        Index("ix_audit_user_time", "user_id", "created_at"),
        Index("ix_audit_resource", "resource_type", "resource_id"),
    )
```

### 6.2 Alembic Migrations (named and ordered)

| Revision | Name | Purpose |
|----------|------|---------|
| `001` | `initial_users` | Create `users`, `oauth_accounts` |
| `002` | `initial_chats` | Create `chats`, `messages`, `system_prompts` |
| `003` | `add_refresh_tokens` | Create `refresh_tokens` table |
| `004` | `add_outbox` | Create `outbox_events` table |
| `005` | `add_idempotency` | Create `idempotency_keys` table |
| `006` | `add_audit_log` | Create `audit_logs` table |
| `007` | `add_message_model_column` | Add `model` column to `messages` |
| `008` | `add_message_completed_at` | Add `completed_at` column to `messages` |
| `009` | `add_indexes_perf` | Add composite indexes for polling, listing |
| `010` | `add_chat_token_total` | Add `token_total` column to `chats` |

---

## 7. API Surface

### 7.1 Common Response Envelope

Success (200, 201):
```json
{"data": <payload>}
```

List (200):
```json
{"data": [...], "pagination": {"cursor": "...", "has_more": true, "count": 42}}
```

Error:
```json
{"error": {"code": "ERROR_CODE", "message": "Human readable", "details": {}, "trace_id": "..."}}
```

### 7.2 Endpoints

#### Health & Meta

| Method | Path | Auth | Description | Request | Response |
|--------|------|------|-------------|---------|----------|
| `GET` | `/healthz` | No | Liveness probe | — | `{"status": "ok"}` |
| `GET` | `/readyz` | No | Readiness (DB reachable) | — | `{"status": "ok", "checks": {"db": "ok"}}` |
| `GET` | `/version` | No | App version | — | `{"version": "0.1.0"}` |

#### Authentication

| Method | Path | Auth | Description | Request | Response |
|--------|------|------|-------------|---------|----------|
| `GET` | `/auth/login/{provider}` | No | Start OAuth flow | provider=`google|github` | 302 redirect |
| `GET` | `/auth/callback/{provider}` | No | OAuth callback | `?code=&state=` | 302 to app, sets cookies |
| `POST` | `/auth/logout` | Yes | Invalidate refresh token | — | 204 |
| `POST` | `/auth/refresh` | No* | Refresh access token | Cookie `refresh_token` | 200, new cookies |
| `GET` | `/me` | Yes | Current user profile | — | User schema |

*Refresh endpoint reads refresh token from cookie.

#### Chats

| Method | Path | Auth | Idempotent | Rate Class | Description |
|--------|------|------|------------|------------|-------------|
| `GET` | `/chats` | Yes | No | — | List user's chats (cursor paginated by `updated_at`) |
| `POST` | `/chats` | Yes | Yes | `chat:write` | Create new chat |
| `GET` | `/chats/{chat_id}` | Yes | No | — | Get chat detail |
| `PATCH` | `/chats/{chat_id}` | Yes | No | `chat:write` | Update title, system_prompt_id |
| `DELETE` | `/chats/{chat_id}` | Yes | No | `chat:write` | Archive chat (soft delete) |

**POST /chats request:**
```json
{"title": "My Chat", "model": "deepseek-chat", "system_prompt_id": "uuid-or-null"}
```
Response: `201 {"data": {ChatObject}}`

**GET /chats query params:** `?cursor={updated_at_iso}&limit=20&archived=false`

#### Messages

| Method | Path | Auth | Idempotent | Rate Class | Description |
|--------|------|------|------------|------------|-------------|
| `GET` | `/chats/{chat_id}/messages` | Yes | No | — | List messages (cursor, oldest-first) |
| `POST` | `/chats/{chat_id}/messages` | Yes | Yes | `chat:send` | Send message, get SSE URL |
| `GET` | `/chats/{chat_id}/messages/{message_id}/stream` | Yes | No | — | SSE token stream |
| `POST` | `/chats/{chat_id}/messages/{message_id}/cancel` | Yes | No | — | Cancel in-progress stream |

**POST /chats/{chat_id}/messages request:**
```json
{"content": "string (max 32000 chars)", "model": "deepseek-chat", "temperature": 0.7, "max_tokens": 4096, "stream": true}
```
Header: `Idempotency-Key: uuid`

Response `202`:
```json
{"data": {"message_id": "uuid", "stream_url": "/chats/.../messages/uuid/stream", "status": "pending"}}
```

**GET /chats/{chat_id}/messages query:** `?cursor={created_at_iso}&limit=50`

#### System Prompts

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| `GET` | `/system-prompts` | Yes | List user's prompts |
| `POST` | `/system-prompts` | Yes | Create prompt |
| `GET` | `/system-prompts/{id}` | Yes | Get prompt |
| `PATCH` | `/system-prompts/{id}` | Yes | Update prompt |
| `DELETE` | `/system-prompts/{id}` | Yes | Delete (not if used by active chat) |

**POST /system-prompts request:**
```json
{"name": "Coding Helper", "content": "You are a helpful programming assistant...", "is_default": false}
```

#### Admin

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| `GET` | `/admin/outbox` | Admin | List outbox events (filtered by status) |
| `POST` | `/admin/outbox/{event_id}/retry` | Admin | Force retry dead event |
| `GET` | `/admin/outbox/stats` | Admin | Count per status |

#### Metrics (optional)

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| `GET` | `/metrics` | No | Prometheus text format (only if `METRICS_ENABLED=true`) |

### 7.3 Error Codes

| Code | HTTP | Description |
|------|------|-------------|
| `AUTH_REQUIRED` | 401 | No valid auth token |
| `AUTH_INVALID` | 401 | Token expired or invalid |
| `AUTH_FORBIDDEN` | 403 | Insufficient role (admin required) |
| `AUTH_CSRF_MISMATCH` | 403 | CSRF token invalid |
| `RATE_LIMITED` | 429 | Too many requests |
| `IDEMPOTENCY_CONFLICT` | 409 | Same key, different body |
| `VALIDATION_ERROR` | 422 | Request body validation failed |
| `NOT_FOUND` | 404 | Resource not found |
| `CHAT_NOT_FOUND` | 404 | Chat does not exist or not owned |
| `MESSAGE_NOT_FOUND` | 404 | Message not found |
| `CHAT_ARCHIVED` | 400 | Chat is archived, cannot modify |
| `MAX_CHATS_REACHED` | 400 | User has maximum allowed chats |
| `MAX_MESSAGES_REACHED` | 400 | Chat message limit reached |
| `PROMPT_IN_USE` | 409 | Cannot delete system prompt used by active chat |
| `LLM_TIMEOUT` | 504 | LLM request timed out |
| `LLM_UPSTREAM_ERROR` | 502 | LLM upstream returned error |
| `LLM_CONTENT_FILTERED` | 400 | Content blocked by safety filter |
| `LLM_TOKEN_LIMIT` | 400 | Request exceeds model token limit |
| `LLM_PROVIDER_UNAVAILABLE` | 503 | Provider not configured or connection failed |
| `CIRCUIT_OPEN` | 503 | Circuit breaker is open, try later |
| `STREAM_NOT_FOUND` | 404 | SSE stream expired or never started |
| `STREAM_ALREADY_CANCELLED` | 409 | Stream already cancelled |
| `INTERNAL_ERROR` | 500 | Unexpected server error |

---

## 8. SSE Protocol

### Event Types

| Event Name | Payload | Occurs |
|------------|---------|--------|
| `token` | `{"token": "He", "index": 0}` | Each token as it streams |
| `thinking` | `{"content": "..."}` | Optional reasoning tokens (DeepSeek-R1) |
| `usage` | `{"prompt_tokens": 150, "completion_tokens": 80}` | After stream completes |
| `done` | `{"total_tokens": 230, "finish_reason": "stop"}` | Successful completion |
| `error` | `{"code": "LLM_UPSTREAM_ERROR", "message": "..."}` | Stream error |
| `cancelled` | `{}` | Stream cancelled by user |
| `heartbeat` | `{}` | Every 15s while awaiting first token |

### Transport Rules
- Content-Type: `text/event-stream`
- Cache-Control: `no-cache`
- Connection: `keep-alive`
- Each event terminated by `\n\n`
- Reconnection not supported (one-shot stream ID)

### Client Disconnect
When the SSE HTTP connection drops:
1. Server MUST stop iterating the LLM stream generator
2. Server MUST call `httpx.Request.close()` on the upstream connection
3. Server MUST update the message status to `cancelled`
4. Tokens consumed before cancellation are still billed and recorded

---

## 9. LLM Provider Interface

### 9.1 Abstract Provider

`atrium/llm/base.py`:

```python
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import AsyncIterator, Literal


@dataclass
class Usage:
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


@dataclass
class StreamChunk:
    content: str
    index: int
    finish_reason: str | None = None
    usage: Usage | None = None


@dataclass
class ChatResult:
    content: str
    finish_reason: str
    usage: Usage
    model: str


@dataclass
class ModelInfo:
    id: str
    display_name: str
    context_window: int
    max_output_tokens: int
    supports_streaming: bool = True
    supports_reasoning: bool = False


Role = Literal["system", "user", "assistant", "tool"]


@dataclass
class Message:
    role: Role
    content: str
    name: str | None = None


class LLMProvider(ABC):
    """Abstract interface for LLM backends."""

    @abstractmethod
    async def chat(self, messages: list[Message], *, model: str, temperature: float = 0.7, max_tokens: int = 4096, timeout: int = 60) -> ChatResult:
        """Non-streaming chat completion."""
        ...

    @abstractmethod
    async def stream_chat(self, messages: list[Message], *, model: str, temperature: float = 0.7, max_tokens: int = 4096, timeout: int = 120) -> AsyncIterator[StreamChunk]:
        """Streaming chat completion. Yields chunks until done."""
        ...

    @abstractmethod
    def count_tokens(self, messages: list[Message], model: str) -> int:
        """Estimate token count for a set of messages."""
        ...

    @abstractmethod
    def supported_models(self) -> list[ModelInfo]:
        """List models supported by this provider."""
        ...

    @property
    @abstractmethod
    def name(self) -> str:
        """Unique provider identifier, e.g. 'deepseek', 'openai_compat'."""
        ...
```

### 9.2 DeepSeek Provider

`atrium/llm/deepseek.py`:

```python
import httpx
import json
from .base import LLMProvider, Message, ChatResult, StreamChunk, Usage, ModelInfo
from typing import AsyncIterator


class DeepSeekProvider(LLMProvider):
    name: str = "deepseek"

    def __init__(self, api_key: str, base_url: str = "https://api.deepseek.com"):
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._chat_url = f"{self._base_url}/chat/completions"

    async def chat(self, messages, *, model, temperature=0.7, max_tokens=4096, timeout=60) -> ChatResult:
        payload = self._build_payload(messages, model, temperature, max_tokens, stream=False)
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(self._chat_url, json=payload,
                headers={"Authorization": f"Bearer {self._api_key}"})
            resp.raise_for_status()
            data = resp.json()
            choice = data["choices"][0]["message"]
            usage = Usage(**data["usage"])
            return ChatResult(content=choice["content"],
                finish_reason=choice.get("finish_reason", "stop"),
                usage=usage, model=data["model"])

    async def stream_chat(self, messages, *, model, temperature=0.7, max_tokens=4096, timeout=120) -> AsyncIterator[StreamChunk]:
        payload = self._build_payload(messages, model, temperature, max_tokens, stream=True)
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream("POST", self._chat_url, json=payload,
                headers={"Authorization": f"Bearer {self._api_key}"}) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    data_str = line[len("data: "):]
                    if data_str == "[DONE]":
                        break
                    chunk_data = json.loads(data_str)
                    delta = chunk_data.get("choices", [{}])[0].get("delta", {})
                    content = delta.get("content", "")
                    if content:
                        yield StreamChunk(content=content,
                            index=chunk_data.get("choices", [{}])[0].get("index", 0))
                    if "usage" in chunk_data and chunk_data["usage"]:
                        final_usage = Usage(**chunk_data["usage"])
                        yield StreamChunk(content="", index=-1, usage=final_usage, finish_reason="stop")

    def count_tokens(self, messages, model):
        try:
            import tiktoken
            enc = tiktoken.encoding_for_model("gpt-4")
        except Exception:
            return sum(len(m.content.split()) for m in messages)
        return sum(len(enc.encode(m.content)) for m in messages) + len(messages) * 3

    def supported_models(self):
        return [
            ModelInfo(id="deepseek-chat", display_name="DeepSeek Chat (V3)", context_window=128000, max_output_tokens=4096),
            ModelInfo(id="deepseek-reasoner", display_name="DeepSeek Reasoner (R1)", context_window=128000, max_output_tokens=8192, supports_reasoning=True),
        ]

    def _build_payload(self, messages, model, temperature, max_tokens, stream):
        return {"model": model, "messages": [{"role": m.role, "content": m.content} for m in messages],
                "temperature": temperature, "max_tokens": max_tokens, "stream": stream}
```

### 9.3 OpenAI-Compatible Provider

`atrium/llm/openai_compat.py`:

```python
import httpx
import json
from .base import LLMProvider, Message, ChatResult, StreamChunk, Usage, ModelInfo
from typing import AsyncIterator


class OpenAICompatProvider(LLMProvider):
    """Adapter for Ollama, LM Studio, vLLM, and any OpenAI-compatible endpoint."""
    name: str = "openai_compat"

    def __init__(self, api_key: str = "ollama", base_url: str = "http://localhost:11434/v1"):
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._chat_url = f"{self._base_url}/chat/completions"
        self._models_url = f"{self._base_url}/models"

    async def chat(self, messages, *, model, temperature=0.7, max_tokens=4096, timeout=60) -> ChatResult:
        payload = self._build_payload(messages, model, temperature, max_tokens, stream=False)
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(self._chat_url, json=payload,
                headers={"Authorization": f"Bearer {self._api_key}"})
            resp.raise_for_status()
            data = resp.json()
            choice = data["choices"][0]["message"]
            usage = Usage(**data.get("usage", {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}))
            return ChatResult(content=choice["content"],
                finish_reason=choice.get("finish_reason", "stop"),
                usage=usage, model=data.get("model", model))

    async def stream_chat(self, messages, *, model, temperature=0.7, max_tokens=4096, timeout=120) -> AsyncIterator[StreamChunk]:
        # Same pattern as DeepSeekProvider.stream_chat
        payload = self._build_payload(messages, model, temperature, max_tokens, stream=True)
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream("POST", self._chat_url, json=payload,
                headers={"Authorization": f"Bearer {self._api_key}"}) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    data_str = line[len("data: "):]
                    if data_str == "[DONE]":
                        break
                    chunk_data = json.loads(data_str)
                    delta = chunk_data.get("choices", [{}])[0].get("delta", {})
                    content = delta.get("content", "")
                    if content:
                        yield StreamChunk(content=content,
                            index=chunk_data.get("choices", [{}])[0].get("index", 0))
                    if "usage" in chunk_data and chunk_data["usage"]:
                        yield StreamChunk(content="", index=-1, usage=Usage(**chunk_data["usage"]), finish_reason="stop")

    def count_tokens(self, messages, model):
        return sum(int(len(m.content.split()) * 0.75) + 3 for m in messages)

    def supported_models(self):
        return [ModelInfo(id="local-model", display_name="Local Model", context_window=4096, max_output_tokens=1024)]

    def _build_payload(self, messages, model, temperature, max_tokens, stream):
        return {"model": model, "messages": [{"role": m.role, "content": m.content} for m in messages],
                "temperature": temperature, "max_tokens": max_tokens, "stream": stream}
```

### 9.4 Registry

`atrium/llm/registry.py`:

```python
from .base import LLMProvider

_providers: dict[str, LLMProvider] = {}

def register(provider: LLMProvider) -> None:
    _providers[provider.name] = provider

def get(name: str) -> LLMProvider:
    if name not in _providers:
        raise KeyError(f"Provider '{name}' not registered. Available: {list(_providers.keys())}")
    return _providers[name]

def list_providers() -> list[str]:
    return list(_providers.keys())
```

---

## 10. Reliability Components

### 10.1 Circuit Breaker

`atrium/reliability/circuit_breaker.py`:

```python
import asyncio
import time
from enum import Enum
from dataclasses import dataclass
import structlog

logger = structlog.get_logger()


class State(str, Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitBreakerError(Exception):
    def __init__(self, name: str):
        super().__init__(f"Circuit '{name}' is OPEN")
        self.name = name


@dataclass
class CircuitBreaker:
    name: str
    failure_threshold: int = 5
    recovery_timeout_s: float = 30.0
    half_open_max_calls: int = 1

    _state: State = State.CLOSED
    _failure_count: int = 0
    _opened_at: float = 0.0
    _half_open_in_flight: int = 0

    def __post_init__(self):
        self._lock = asyncio.Lock()

    async def call(self, coro, *args, **kwargs):
        async with self._lock:
            if self._state == State.OPEN:
                if time.monotonic() - self._opened_at >= self.recovery_timeout_s:
                    self._state = State.HALF_OPEN
                    logger.info("circuit_half_open", name=self.name)
                else:
                    raise CircuitBreakerError(self.name)
            if self._state == State.HALF_OPEN:
                if self._half_open_in_flight >= self.half_open_max_calls:
                    raise CircuitBreakerError(self.name)
                self._half_open_in_flight += 1
                try:
                    result = await coro(*args, **kwargs)
                    self._on_success()
                    return result
                except Exception:
                    self._on_failure()
                    raise
                finally:
                    self._half_open_in_flight -= 1
            try:
                result = await coro(*args, **kwargs)
                self._on_success()
                return result
            except Exception:
                self._on_failure()
                raise

    def _on_success(self):
        self._failure_count = 0
        self._state = State.CLOSED
        self._opened_at = 0.0

    def _on_failure(self):
        self._failure_count += 1
        if self._failure_count >= self.failure_threshold:
            self._state = State.OPEN
            self._opened_at = time.monotonic()
            logger.warning("circuit_opened", name=self.name, failures=self._failure_count)

    @property
    def state(self) -> State:
        return self._state
```

Redis-backed variant uses Lua script for atomic state transitions (see Appendix H).

### 10.2 Rate Limiter — Token Bucket

`atrium/reliability/rate_limiter.py`:

```python
import time
import asyncio
from dataclasses import dataclass, field
import structlog

logger = structlog.get_logger()


class RateLimitExceeded(Exception):
    def __init__(self, retry_after_s: float):
        super().__init__(f"Rate limit exceeded. Retry after {retry_after_s:.0f}s")
        self.retry_after_s = retry_after_s


@dataclass
class BucketConfig:
    rate_per_second: float
    capacity: int


class InMemoryBucket:
    def __init__(self, config: BucketConfig):
        self.config = config
        self.tokens: float = float(config.capacity)
        self.last_refill: float = time.monotonic()
        self._lock = asyncio.Lock()

    async def consume(self, tokens: int = 1) -> bool:
        async with self._lock:
            self._refill()
            if self.tokens >= tokens:
                self.tokens -= tokens
                return True
            return False

    def _refill(self):
        now = time.monotonic()
        elapsed = now - self.last_refill
        self.tokens = min(self.config.capacity, self.tokens + elapsed * self.config.rate_per_second)
        self.last_refill = now

    @property
    def retry_after_s(self) -> float:
        if self.tokens >= 1:
            return 0.0
        return (1.0 - self.tokens) / self.config.rate_per_second


class RateLimiter:
    def __init__(self):
        self._buckets: dict[str, InMemoryBucket] = {}

    def get_bucket(self, key: str, config: BucketConfig) -> InMemoryBucket:
        if key not in self._buckets:
            self._buckets[key] = InMemoryBucket(config)
        return self._buckets[key]

    async def check(self, key: str, config: BucketConfig, tokens: int = 1) -> None:
        bucket = self.get_bucket(key, config)
        if not await bucket.consume(tokens):
            retry = bucket.retry_after_s
            raise RateLimitExceeded(retry)


rate_limiter = RateLimiter()
```

**Bucket configs (derived from settings):**

```python
# Chat: 20 req/min = 0.333 req/sec, burst of 5
CHAT_SEND_CONFIG = BucketConfig(
    rate_per_second=20.0 / 60.0,
    capacity=5,
)
# Auth: 10 req/min = 0.167 req/sec, burst of 3
AUTH_CONFIG = BucketConfig(
    rate_per_second=10.0 / 60.0,
    capacity=3,
)
```

Redis-backed: Lua script executes atomic EVAL (see Appendix G).

### 10.3 Idempotency

`atrium/reliability/idempotency.py`:

```python
import hashlib
import json
from datetime import datetime, timezone, timedelta

IDEMPOTENCY_TTL_HOURS = 24


class IdempotencyConflictError(Exception):
    def __init__(self, key: str):
        super().__init__(f"Idempotency key conflict: {key}")


class IdempotencyStore:

    @staticmethod
    async def get(session, key: str, user_id: str) -> dict | None:
        from atrium.db.models import IdempotencyKeyModel
        from sqlalchemy import select
        result = await session.execute(
            select(IdempotencyKeyModel).where(
                IdempotencyKeyModel.key == key,
                IdempotencyKeyModel.user_id == user_id,
                IdempotencyKeyModel.expires_at > datetime.now(timezone.utc),
            )
        )
        entry = result.scalar_one_or_none()
        if entry:
            return {
                "response_json": entry.response_json,
                "status_code": entry.status_code,
                "request_hash": entry.request_hash,
            }
        return None

    @staticmethod
    async def put(session, key: str, user_id: str, request_body: dict, response_json: str, status_code: int) -> None:
        from atrium.db.models import IdempotencyKeyModel
        request_hash = hashlib.sha256(json.dumps(request_body, sort_keys=True).encode()).hexdigest()
        entry = IdempotencyKeyModel(
            key=key, user_id=user_id, request_hash=request_hash,
            response_json=response_json, status_code=status_code,
            created_at=datetime.now(timezone.utc),
            expires_at=datetime.now(timezone.utc) + timedelta(hours=IDEMPOTENCY_TTL_HOURS),
        )
        session.add(entry)

    @staticmethod
    async def check_conflict(session, key: str, user_id: str, request_body: dict) -> None:
        current_hash = hashlib.sha256(json.dumps(request_body, sort_keys=True).encode()).hexdigest()
        existing = await IdempotencyStore.get(session, key, user_id)
        if existing and existing["request_hash"] != current_hash:
            raise IdempotencyConflictError(key)
```

**Middleware flow:** Client sends `Idempotency-Key: uuid` header on POST. Before processing: check if key exists → return cached response. After successful processing: store response with 24h TTL. Conflict if same key + different body → 409.

### 10.4 Retry Decorator

`atrium/reliability/retry.py`:

```python
import asyncio
import random
from functools import wraps

def with_retry(max_attempts: int = 3, base_delay: float = 1.0, multiplier: float = 2.0):
    def decorator(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            last_exc = None
            for attempt in range(max_attempts):
                try:
                    return await func(*args, **kwargs)
                except Exception as e:
                    last_exc = e
                    if attempt == max_attempts - 1:
                        raise
                    delay = base_delay * (multiplier ** attempt)
                    jitter = random.uniform(0, delay * 0.5)
                    await asyncio.sleep(delay + jitter)
            raise last_exc
        return wrapper
    return decorator
```

---

## 11. Outbox Pattern

### Transactional Write

In `services/chat_service.py`, message creation MUST happen in same transaction as outbox event:

```python
# Pseudocode — transactional pattern
async with session.begin():
    # 1. Verify ownership
    chat = await session.get(ChatModel, chat_id)
    if not chat or chat.user_id != user_id:
        raise NotFoundError()

    # 2. Create user message
    msg = MessageModel(chat_id=chat_id, role="user", content=content, status="completed")
    session.add(msg)

    # 3. Update chat counters
    chat.message_count += 1
    chat.updated_at = datetime.now(timezone.utc)

    # 4. Outbox event in SAME transaction
    outbox = OutboxEventModel(
        aggregate_type="chat", aggregate_id=chat_id,
        event_type="message.created",
        payload_json=json.dumps({"message_id": msg.id, "role": "user"}),
    )
    session.add(outbox)
    await session.flush()
```

### Worker

`atrium/outbox/worker.py`:

```python
import asyncio
import json
import time
from datetime import datetime, timezone
import structlog
from atrium.config import settings
from atrium.db.models import OutboxEventModel
from sqlalchemy import select, and_

logger = structlog.get_logger()


class OutboxWorker:
    def __init__(self):
        self._running = False
        self._task = None
        self._dispatchers: dict[str, callable] = {}

    def register_dispatcher(self, event_type: str, handler: callable):
        self._dispatchers[event_type] = handler

    async def start(self):
        if not settings.outbox_enabled:
            logger.info("outbox_disabled")
            return
        self._running = True
        self._task = asyncio.create_task(self._loop())
        logger.info("outbox_worker_started")

    async def stop(self):
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("outbox_worker_stopped")

    async def _loop(self):
        while self._running:
            try:
                await self._tick()
            except Exception:
                logger.exception("outbox_tick_error")
            await asyncio.sleep(settings.outbox_poll_interval_s)

    async def _tick(self):
        from atrium.db.session import async_session_factory
        async with async_session_factory() as session:
            async with session.begin():
                now = datetime.now(timezone.utc)
                result = await session.execute(
                    select(OutboxEventModel)
                    .where(and_(
                        OutboxEventModel.status == "pending",
                        OutboxEventModel.available_at <= now,
                    ))
                    .order_by(OutboxEventModel.created_at)
                    .limit(settings.outbox_batch_size)
                    .with_for_update(skip_locked=True)
                )
                events = result.scalars().all()
                if not events:
                    return
                for event in events:
                    try:
                        await self._dispatch(event)
                        event.status = "dispatched"
                        event.dispatched_at = now
                    except Exception as e:
                        event.attempts += 1
                        event.last_error = str(e)
                        if event.attempts >= settings.outbox_max_retries:
                            event.status = "dead"
                            logger.error("outbox_dead", event_id=event.id, error=str(e))
                        else:
                            backoff = settings.outbox_retry_backoff_base_s * (settings.outbox_retry_backoff_multiplier ** (event.attempts - 1))
                            event.available_at = datetime.fromtimestamp(time.time() + backoff, tz=timezone.utc)
                            logger.warning("outbox_retry", event_id=event.id, attempt=event.attempts, backoff_s=backoff)

    async def _dispatch(self, event: OutboxEventModel):
        handler = self._dispatchers.get(event.event_type)
        if handler:
            payload = json.loads(event.payload_json)
            await handler(event.event_type, payload)
```

### Event Types

| Event Type | Payload Fields | Emitted When |
|-----------|---------------|-------------|
| `message.created` | `message_id`, `role` | User or assistant message saved to DB |
| `message.completed` | `message_id`, `token_count` | LLM response fully collected |
| `message.failed` | `message_id`, `error` | LLM call failed |
| `chat.created` | `chat_id` | New chat created |
| `user.registered` | `user_id`, `email`, `provider` | First OAuth login |

### Event Handlers

`atrium/events/handlers.py`:

```python
async def handle_message_completed(event_type: str, payload: dict):
    """Log analytics, fire webhooks, update metrics."""
    logger.info("message_completed", message_id=payload.get("message_id"))

async def handle_user_registered(event_type: str, payload: dict):
    """Send welcome, provision default system prompt."""
    logger.info("user_registered", user_id=payload.get("user_id"))

def register_handlers(worker: OutboxWorker):
    worker.register_dispatcher("message.completed", handle_message_completed)
    worker.register_dispatcher("message.failed", handle_message_completed)
    worker.register_dispatcher("user.registered", handle_user_registered)
```

---

## 12. Context Builder & Token Management

`atrium/services/context_builder.py`:

```python
from dataclasses import dataclass
from .token_counter import TokenCounter
import structlog

logger = structlog.get_logger()
CONTEXT_RESERVE_RATIO = 0.7  # Trigger summarization at 70% of context window


@dataclass
class ContextResult:
    messages: list[dict]  # ready for LLM provider (role + content)
    token_count: int
    was_compressed: bool
    message_count: int


class ContextBuilder:
    def __init__(self, token_counter: TokenCounter, model_context_window: int = 128000):
        self._counter = token_counter
        self._model_context_window = model_context_window

    async def build(self, chat, new_message: str, system_prompt: str | None = None, reserve_tokens: int = 4096) -> ContextResult:
        max_usable = self._model_context_window - reserve_tokens
        trigger_at = int(max_usable * CONTEXT_RESERVE_RATIO)
        messages = []

        # System prompt always first
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})

        # Append existing messages until near token limit
        existing_count = self._counter.count(messages)
        needs_compression = False
        for m in chat.messages:
            token_est = self._counter.count([{"role": m.role, "content": m.content}])
            if existing_count + token_est > trigger_at:
                needs_compression = True
                break
            messages.append({"role": m.role, "content": m.content})
            existing_count += token_est

        # New message
        messages.append({"role": "user", "content": new_message})
        total = self._counter.count(messages)

        if needs_compression:
            messages = self._compress(messages, total, trigger_at)
            logger.info("context_compressed", chat_id=chat.id, before=total, after=len(messages))

        return ContextResult(
            messages=messages,
            token_count=self._counter.count(messages),
            was_compressed=needs_compression,
            message_count=len(messages),
        )

    def _compress(self, messages: list[dict], current_tokens: int, max_tokens: int) -> list[dict]:
        keep_count = max(4, int(len(messages) * 0.2))
        system_prompts = [m for m in messages if m["role"] == "system"]
        conversation = [m for m in messages if m["role"] != "system"]
        kept = system_prompts + conversation[-keep_count:]
        dropped = conversation[:-keep_count]
        if dropped:
            summary_line = f"[Earlier conversation: {len(dropped)} messages omitted to conserve tokens]"
            kept.insert(len(system_prompts), {"role": "system", "content": summary_line})
        return kept

    def set_context_window(self, tokens: int):
        self._model_context_window = tokens
```

`atrium/services/token_counter.py`:

```python
class TokenCounter:
    def __init__(self):
        try:
            import tiktoken
            self._encoding = tiktoken.encoding_for_model("gpt-4")
            self._has_encoder = True
        except ImportError:
            self._encoding = None
            self._has_encoder = False

    def count(self, messages: list[dict]) -> int:
        if self._has_encoder:
            total = 0
            for m in messages:
                total += len(self._encoding.encode(m.get("content", "")))
            total += len(messages) * 3  # message envelope overhead
            return total
        return sum(int(len(m.get("content", "").split()) * 0.75) + 3 for m in messages)
```

---

## 13. Cache Service

`atrium/services/cache_service.py`:

```python
import hashlib
import json
from collections import OrderedDict
from dataclasses import dataclass, field
import asyncio
import time
from atrium.config import settings
import structlog

logger = structlog.get_logger()


class CacheBackend:
    async def get(self, key: str) -> str | None: ...
    async def set(self, key: str, value: str, ttl_s: int) -> None: ...
    async def delete(self, key: str) -> None: ...
    async def clear_user(self, user_id: str) -> None: ...


class InMemoryCache(CacheBackend):
    def __init__(self, max_entries: int = 1000):
        self._store: OrderedDict = OrderedDict()
        self._expiry: dict[str, float] = {}
        self._max_entries = max_entries
        self._lock = asyncio.Lock()

    async def get(self, key: str) -> str | None:
        async with self._lock:
            if key not in self._store:
                return None
            if time.monotonic() > self._expiry.get(key, 0):
                del self._store[key]
                del self._expiry[key]
                return None
            self._store.move_to_end(key)
            return self._store[key]

    async def set(self, key: str, value: str, ttl_s: int) -> None:
        async with self._lock:
            if key in self._store:
                self._store.move_to_end(key)
            else:
                while len(self._store) >= self._max_entries:
                    self._store.popitem(last=False)
            self._store[key] = value
            self._expiry[key] = time.monotonic() + ttl_s

    async def delete(self, key: str) -> None:
        async with self._lock:
            self._store.pop(key, None)
            self._expiry.pop(key, None)

    async def clear_user(self, user_id: str) -> None:
        prefix = f"cache:llm:{user_id}:"
        async with self._lock:
            to_delete = [k for k in self._store if k.startswith(prefix)]
            for k in to_delete:
                del self._store[k]
                del self._expiry[k]


class CacheService:
    def __init__(self, backend: CacheBackend | None = None):
        self.backend = backend or InMemoryCache(max_entries=settings.cache_max_entries)
        self._in_flight: dict[str, asyncio.Event] = {}
        self._inflight_lock = asyncio.Lock()

    def _make_key(self, user_id: str, model: str, messages: list[dict]) -> str:
        canonical = json.dumps(
            [{"role": m["role"], "content": m["content"]} for m in messages], sort_keys=True)
        message_hash = hashlib.sha256(canonical.encode()).hexdigest()
        return f"cache:llm:{user_id}:{model}:{message_hash}"

    async def get(self, user_id: str, model: str, messages: list[dict]) -> str | None:
        key = self._make_key(user_id, model, messages)
        value = await self.backend.get(key)
        if value:
            logger.debug("cache_hit", user_id=user_id, model=model)
        return value

    async def set(self, user_id: str, model: str, messages: list[dict], response: str) -> None:
        key = self._make_key(user_id, model, messages)
        await self.backend.set(key, response, settings.cache_ttl_s)

    async def get_or_compute(self, user_id, model, messages, computer):
        """Cache stampede protection: single-flight per key."""
        key = self._make_key(user_id, model, messages)
        cached = await self.backend.get(key)
        if cached:
            return cached
        async with self._inflight_lock:
            if key in self._in_flight:
                event = self._in_flight[key]
            else:
                event = asyncio.Event()
                self._in_flight[key] = event
        if event.is_set():
            return await self.backend.get(key)
        await event.wait()
        cached_again = await self.backend.get(key)
        if cached_again:
            return cached_again
        try:
            result = await computer()
            await self.backend.set(key, result, settings.cache_ttl_s)
            return result
        finally:
            async with self._inflight_lock:
                ev = self._in_flight.pop(key, None)
                if ev:
                    ev.set()
```

---

## 14. Authentication & Authorization

### 14.1 OAuth Providers

`atrium/oauth/base.py`:

```python
from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class OAuthUserInfo:
    provider: str
    provider_subject: str
    email: str
    display_name: str
    avatar_url: str | None


class OAuthProvider(ABC):
    name: str

    @abstractmethod
    def get_authorization_url(self, redirect_uri: str, state: str, code_verifier: str) -> str: ...

    @abstractmethod
    async def exchange_code(self, code: str, redirect_uri: str, code_verifier: str) -> dict: ...

    @abstractmethod
    async def get_user_info(self, access_token: str) -> OAuthUserInfo: ...
```

`atrium/oauth/google.py`:

```python
from authlib.integrations.httpx_client import AsyncOAuth2Client
from .base import OAuthProvider, OAuthUserInfo


class GoogleOAuth(OAuthProvider):
    name = "google"
    AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
    TOKEN_URL = "https://oauth2.googleapis.com/token"
    USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
    SCOPE = "openid email profile"

    def __init__(self, client_id: str, client_secret: str):
        self._client_id = client_id
        self._client_secret = client_secret

    def get_authorization_url(self, redirect_uri, state, code_verifier):
        client = AsyncOAuth2Client(self._client_id, self._client_secret)
        return client.create_authorization_url(
            self.AUTHORIZE_URL, redirect_uri=redirect_uri, scope=self.SCOPE,
            state=state, code_verifier=code_verifier, code_challenge_method="S256")[0]

    async def exchange_code(self, code, redirect_uri, code_verifier):
        client = AsyncOAuth2Client(self._client_id, self._client_secret)
        return await client.fetch_token(self.TOKEN_URL, code=code, redirect_uri=redirect_uri, code_verifier=code_verifier)

    async def get_user_info(self, access_token):
        client = AsyncOAuth2Client(self._client_id, self._client_secret, token={"access_token": access_token})
        resp = await client.get(self.USERINFO_URL)
        resp.raise_for_status()
        data = resp.json()
        return OAuthUserInfo(provider="google", provider_subject=data["sub"],
            email=data.get("email", data["sub"]), display_name=data.get("name", data["sub"]),
            avatar_url=data.get("picture"))
```

`atrium/oauth/github.py`:

```python
import httpx
from urllib.parse import urlencode
from .base import OAuthProvider, OAuthUserInfo


class GitHubOAuth(OAuthProvider):
    name = "github"
    AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
    TOKEN_URL = "https://github.com/login/oauth/access_token"
    USERINFO_URL = "https://api.github.com/user"
    EMAILS_URL = "https://api.github.com/user/emails"
    SCOPE = "user:email"

    def __init__(self, client_id: str, client_secret: str):
        self._client_id = client_id
        self._client_secret = client_secret

    def get_authorization_url(self, redirect_uri, state, code_verifier):
        params = {"client_id": self._client_id, "redirect_uri": redirect_uri, "scope": self.SCOPE, "state": state}
        return f"{self.AUTHORIZE_URL}?{urlencode(params)}"

    async def exchange_code(self, code, redirect_uri, code_verifier):
        async with httpx.AsyncClient() as client:
            resp = await client.post(self.TOKEN_URL, headers={"Accept": "application/json"},
                data={"client_id": self._client_id, "client_secret": self._client_secret, "code": code, "redirect_uri": redirect_uri})
            resp.raise_for_status()
            return resp.json()

    async def get_user_info(self, access_token):
        headers = {"Authorization": f"Bearer {access_token}"}
        async with httpx.AsyncClient() as client:
            user_resp = await client.get(self.USERINFO_URL, headers=headers)
            user_resp.raise_for_status()
            user = user_resp.json()
            email = user.get("email")
            if not email:
                emails_resp = await client.get(self.EMAILS_URL, headers=headers)
                emails_resp.raise_for_status()
                emails = emails_resp.json()
                primary = next((e for e in emails if e.get("primary")), emails[0] if emails else None)
                email = primary["email"] if primary else f"{user['login']}@github.com"
        return OAuthUserInfo(provider="github", provider_subject=str(user["id"]),
            email=email, display_name=user.get("name") or user["login"], avatar_url=user.get("avatar_url"))
```

### 14.2 JWT & CSRF Security

`atrium/core/security.py`:

```python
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
```

### 14.3 Auth Middleware

`atrium/api/middleware.py` (auth portion):

```python
import hmac
import jwt
from fastapi import Request, HTTPException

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

    # CSRF for state-changing methods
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
```

### 14.4 Cookie Setting

Auth routes set cookies with: `httponly=True`, `secure=True` (configurable), `samesite="lax"`, `path="/"`.
Access token: `max_age=15min`. Refresh token: `max_age=30d`.
CSRF cookie: `httponly=False` (JS must read it for `X-CSRF-Token` header).

### 14.5 Row-Level Security

Every DB query MUST include user_id guard:

```python
# NEVER: select(ChatModel).where(ChatModel.id == chat_id)
# ALWAYS:
select(ChatModel).where(ChatModel.id == chat_id, ChatModel.user_id == current_user.id)
```

Dependency `get_current_user` in `atrium/api/deps.py`:


```python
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
```

---

## 15. Audit Logging

`atrium/services/audit_service.py`:

```python
import json
from datetime import datetime, timezone
from atrium.db.models import AuditLogModel
from atrium.config import settings


class AuditService:
    @staticmethod
    async def log(session, user_id: str, action: str, resource_type: str, resource_id: str,
                  metadata: dict | None = None, ip_address: str | None = None, user_agent: str | None = None):
        if not settings.audit_log_enabled:
            return
        entry = AuditLogModel(
            user_id=user_id, action=action, resource_type=resource_type, resource_id=resource_id,
            metadata_json=json.dumps(metadata) if metadata else None,
            ip_address=ip_address, user_agent=user_agent,
            created_at=datetime.now(timezone.utc),
        )
        session.add(entry)
```

**Audited actions:** `user.login`, `user.logout`, `user.registered`, `chat.create`, `chat.delete`, `chat.update`, `message.send`, `message.cancel`, `admin.outbox_retry`, `admin.user_promote`.

---

## 16. Observability

### 16.1 Structured Logging

`atrium/logging.py`:

```python
import structlog
import logging


def setup_logging(log_level: str = "INFO"):
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.stdlib.filter_by_level,
            structlog.stdlib.add_logger_name,
            structlog.stdlib.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.StackInfoRenderer(),
            structlog.dev.set_exc_info,
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )
    logging.basicConfig(format="%(message)s", level=getattr(logging, log_level))
```

**Required log fields per event type:**

| Event | Required Fields |
|-------|----------------|
| `http_request` | `ts`, `level`, `event`, `trace_id`, `method`, `path`, `status`, `latency_ms`, `user_id`, `ip` |
| `llm_call` | `ts`, `level`, `event`, `trace_id`, `provider`, `model`, `stream`, `prompt_tokens`, `completion_tokens`, `latency_ms`, `user_id`, `chat_id`, `cached`, `circuit_breaker_state` |
| `llm_error` | `ts`, `level`, `event`, `trace_id`, `provider`, `error_code`, `error_message`, `latency_ms` |
| `outbox_dispatched` | `ts`, `level`, `event`, `event_id`, `event_type`, `attempts` |
| `circuit_opened` | `ts`, `level`, `event`, `name`, `failures` |
| `cache_hit` / `cache_miss` | `ts`, `level`, `event`, `user_id`, `model` |

### 16.2 Trace ID Middleware

```python
from uuid import uuid4
import structlog


async def trace_id_middleware(request, call_next):
    trace_id = request.headers.get("X-Request-ID", str(uuid4()))
    structlog.contextvars.bind_contextvars(trace_id=trace_id)
    request.state.trace_id = trace_id
    response = await call_next(request)
    response.headers["X-Request-ID"] = trace_id
    structlog.contextvars.unbind_contextvars("trace_id")
    return response
```

### 16.3 Optional Prometheus Metrics

`atrium/observability/metrics.py`:

```python
from prometheus_client import Counter, Histogram, Gauge, generate_latest
from fastapi import APIRouter, Response

router = APIRouter(tags=["metrics"])

http_requests = Counter("atrium_http_requests_total", "Total HTTP requests", ["method", "path", "status"])
llm_calls = Counter("atrium_llm_calls_total", "Total LLM calls", ["provider", "model", "status"])
llm_tokens = Counter("atrium_llm_tokens_total", "Total LLM tokens", ["provider", "model", "type"])
llm_latency = Histogram("atrium_llm_latency_seconds", "LLM call latency", ["provider", "model"])
circuit_state = Gauge("atrium_circuit_breaker_state", "CB state (0=closed, 1=open, 2=half_open)", ["name"])
outbox_lag = Gauge("atrium_outbox_lag_seconds", "Oldest pending event lag", ["aggregate_type"])

@router.get("/metrics")
async def metrics():
    return Response(content=generate_latest(), media_type="text/plain; version=0.0.4")
```

---

## 17. CLI Tools

`atrium/cli/main.py`:

```python
import typer

app = typer.Typer()


@app.command()
def serve():
    """Start the FastAPI server."""
    import uvicorn
    from atrium.config import settings
    uvicorn.run("atrium.main:app", host=settings.host, port=settings.port,
                log_level=settings.log_level.lower(), proxy_headers=settings.behind_proxy)


@app.command()
def migrate():
    """Run database migrations."""
    from alembic.config import Config
    from alembic import command
    alembic_cfg = Config("alembic.ini")
    command.upgrade(alembic_cfg, "head")
    typer.echo("Migrations complete.")


@app.command()
def worker():
    """Run outbox worker as standalone process."""
    import asyncio
    from atrium.outbox.worker import OutboxWorker
    from atrium.events.handlers import register_handlers
    w = OutboxWorker()
    register_handlers(w)
    loop = asyncio.get_event_loop()
    loop.run_until_complete(w.start())
    try:
        loop.run_forever()
    except KeyboardInterrupt:
        loop.run_until_complete(w.stop())


@app.command()
def user_list():
    """List all users."""
    import asyncio
    async def _run():
        from atrium.db.session import async_session_factory
        from atrium.db.models import UserModel
        from sqlalchemy import select
        async with async_session_factory() as session:
            result = await session.execute(select(UserModel))
            for u in result.scalars():
                typer.echo(f"{u.id}\t{u.email}\t{u.role}\t{u.is_active}\t{u.created_at}")
    asyncio.run(_run())


@app.command()
def user_promote(email: str):
    """Promote user to admin by email."""
    import asyncio
    async def _run():
        from atrium.db.session import async_session_factory
        from atrium.db.models import UserModel
        from sqlalchemy import select
        async with async_session_factory() as session:
            result = await session.execute(select(UserModel).where(UserModel.email == email))
            user = result.scalar_one_or_none()
            if not user:
                typer.echo(f"User {email} not found.", err=True)
                raise typer.Exit(1)
            user.role = "admin"
            await session.flush()
            typer.echo(f"Promoted {email} to admin.")
    asyncio.run(_run())


@app.command()
def user_deactivate(email: str):
    """Deactivate a user."""
    import asyncio
    async def _run():
        from atrium.db.session import async_session_factory
        from atrium.db.models import UserModel
        from sqlalchemy import select
        async with async_session_factory() as session:
            result = await session.execute(select(UserModel).where(UserModel.email == email))
            user = result.scalar_one_or_none()
            if not user:
                typer.echo(f"User {email} not found.", err=True)
                raise typer.Exit(1)
            user.is_active = False
            await session.flush()
            typer.echo(f"Deactivated {email}.")
    asyncio.run(_run())


@app.command()
def chat_purge(before: str = typer.Option(..., "--before", help="ISO datetime, e.g. 2025-01-01T00:00:00Z")):
    """Archive chats last updated before given date."""
    import asyncio
    from datetime import datetime, timezone
    async def _run():
        from atrium.db.session import async_session_factory
        from atrium.db.models import ChatModel
        from sqlalchemy import select
        cutoff = datetime.fromisoformat(before).replace(tzinfo=timezone.utc)
        async with async_session_factory() as session:
            result = await session.execute(
                select(ChatModel).where(ChatModel.updated_at < cutoff, ChatModel.archived_at.is_(None)))
            count = 0
            for chat in result.scalars():
                chat.archived_at = datetime.now(timezone.utc)
                count += 1
            await session.flush()
            typer.echo(f"Archived {count} chats.")
    asyncio.run(_run())


@app.command()
def config_check():
    """Validate current configuration."""
    from atrium.config import settings
    errors = []
    if not settings.jwt_secret_ok:
        errors.append("ATRIUM_JWT_SECRET must be >= 32 characters")
    if not settings.csrf_secret_ok:
        errors.append("ATRIUM_CSRF_SECRET must be >= 32 characters")
    oauth_configured = (bool(settings.google_client_id and settings.google_client_secret) or
                        bool(settings.github_client_id and settings.github_client_secret))
    if not oauth_configured:
        errors.append("At least one OAuth provider (Google or GitHub) must be configured")
    if settings.llm_provider == "deepseek" and not settings.deepseek_api_key:
        errors.append("ATRIUM_DEEPSEEK_API_KEY is required when llm_provider=deepseek")
    for err in errors:
        typer.echo(f"ERROR: {err}", err=True)
    if errors:
        typer.echo(f"\n{len(errors)} error(s) found.", err=True)
        raise typer.Exit(1)
    typer.echo("Configuration valid.")


@app.command()
def secrets_generate():
    """Generate secure JWT and CSRF secrets."""
    import secrets
    typer.echo(f"ATRIUM_JWT_SECRET={secrets.token_urlsafe(32)}")
    typer.echo(f"ATRIUM_CSRF_SECRET={secrets.token_urlsafe(32)}")


@app.command()
def backup(output: str = typer.Option("./backup.sql", "--output")):
    """Backup database."""
    import subprocess, shutil
    from atrium.config import settings
    if settings.db_driver == "sqlite":
        shutil.copy2(settings.db_sqlite_path, output)
        typer.echo(f"SQLite backup saved to {output}")
    else:
        subprocess.run(f"pg_dump {settings.effective_db_url} > {output}", shell=True, check=True)
        typer.echo(f"PostgreSQL backup saved to {output}")


@app.command()
def restore(input: str = typer.Option(..., "--input")):
    """Restore database from backup."""
    import subprocess, shutil
    from atrium.config import settings
    if settings.db_driver == "sqlite":
        shutil.copy2(input, settings.db_sqlite_path)
        typer.echo(f"SQLite restored from {input}")
    else:
        subprocess.run(f"psql {settings.effective_db_url} < {input}", shell=True, check=True)
        typer.echo(f"PostgreSQL restored from {input}")
```

---

## 18. Main Application Assembly

`atrium/main.py`:

```python
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from atrium.config import settings
from atrium.logging import setup_logging
from atrium.api.routes import health, auth, chats, messages, admin
from atrium.api.middleware import auth_middleware, trace_id_middleware
from atrium.db.session import init_db, close_db
from atrium.outbox.worker import OutboxWorker
from atrium.events.handlers import register_handlers
from atrium.observability.metrics import router as metrics_router
from atrium.llm.registry import register as llm_register
from atrium.llm.deepseek import DeepSeekProvider
from atrium.llm.openai_compat import OpenAICompatProvider

outbox_worker = OutboxWorker()


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging(settings.log_level)
    await init_db()

    # Register LLM providers
    if settings.llm_provider == "deepseek":
        llm_register(DeepSeekProvider(api_key=settings.deepseek_api_key, base_url=settings.deepseek_base_url))
    elif settings.llm_provider == "openai_compat":
        llm_register(OpenAICompatProvider(api_key=settings.openai_compat_api_key, base_url=settings.openai_compat_base_url))

    # Register event handlers + start worker
    register_handlers(outbox_worker)
    await outbox_worker.start()

    yield

    await outbox_worker.stop()
    await close_db()


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    lifespan=lifespan,
    docs_url="/docs" if settings.debug else None,
    redoc_url=None,
)

# Middleware order matters
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.middleware("http")(trace_id_middleware)
app.middleware("http")(auth_middleware)

# Routes
app.include_router(health.router)
app.include_router(auth.router)
app.include_router(chats.router)
app.include_router(messages.router)
app.include_router(admin.router)

if settings.metrics_enabled:
    app.include_router(metrics_router)
```

---

## 19. Database Session Management

`atrium/db/session.py`:

```python
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from atrium.config import settings
import structlog
import os

logger = structlog.get_logger()

engine = None
async_session_factory: async_sessionmaker | None = None


async def init_db():
    global engine, async_session_factory
    if settings.db_driver == "sqlite":
        db_dir = os.path.dirname(settings.db_sqlite_path)
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)

    url = settings.effective_db_url
    logger.info("db_initializing", driver=settings.db_driver)

    connect_args = {}
    if settings.db_driver == "sqlite":
        connect_args = {"check_same_thread": False}

    engine = create_async_engine(
        url,
        echo=settings.db_echo,
        pool_size=settings.db_pool_size if settings.db_driver == "postgresql" else 1,
        max_overflow=settings.db_pool_overflow if settings.db_driver == "postgresql" else 0,
        connect_args=connect_args,
    )
    async_session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    if settings.db_auto_migrate:
        from alembic.config import Config
        from alembic import command
        alembic_cfg = Config("alembic.ini")
        command.upgrade(alembic_cfg, "head")
        logger.info("db_auto_migrated")


async def close_db():
    if engine:
        await engine.dispose()
        logger.info("db_disposed")
```

---

## 20. Performance Targets

| Metric | Target | Measurement |
|--------|--------|-------------|
| POST /chats/{id}/messages (save only, before LLM) | p95 < 100ms | Server-side middleware timer |
| SSE first token | p95 < LLM provider time + 50ms | `llm_latency_seconds` histogram |
| Concurrent SSE streams (2 vCPU, 2GB) | >= 20 | Load test |
| Worker event lag (create -> dispatched) | p95 < 2s | `outbox_lag_seconds` gauge |
| Memory usage idle | < 200MB | OS metrics |
| Memory per concurrent stream | < 50MB additional | OS metrics |
| Startup time (cold, SQLite) | < 3s | Startup log |
| Startup time (cold, Postgres) | < 5s | Startup log |
| Cache hit ratio (same prompt) | 100% | `atrium_cache_hits_total / total checks` |

---

## 21. Testing Specification

### 21.1 Conventions
- `tests/unit/` for isolated unit tests, `tests/integration/` for DB/API tests
- File naming: `test_{module_name}.py`
- Function naming: `test_{function_name}_{scenario}`
- Use pytest + pytest-asyncio (`asyncio_mode = "auto"`)

### 21.2 Required Fixtures

`tests/conftest.py`:

```python
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from atrium.db.models import Base


@pytest_asyncio.fixture
async def db_session():
    """In-memory SQLite session for tests."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as session:
        yield session
    await engine.dispose()


@pytest.fixture
def fake_llm_provider():
    """Fake LLM provider returning deterministic responses."""
    from atrium.llm.base import LLMProvider, Message, ChatResult, StreamChunk, Usage, ModelInfo
    from typing import AsyncIterator

    class FakeLLM(LLMProvider):
        name = "fake"

        async def chat(self, messages, *, model, temperature=0.7, max_tokens=4096, timeout=60):
            return ChatResult(content="Fake response", finish_reason="stop",
                usage=Usage(prompt_tokens=10, completion_tokens=2, total_tokens=12), model="fake-model")

        async def stream_chat(self, messages, *, model, temperature=0.7, max_tokens=4096, timeout=120):
            for i, word in enumerate(["Hello", " world", "!"]):
                yield StreamChunk(content=word, index=i)
            yield StreamChunk(content="", index=-1,
                usage=Usage(prompt_tokens=10, completion_tokens=3, total_tokens=13), finish_reason="stop")

        def count_tokens(self, messages, model):
            return sum(len(m.content) for m in messages)

        def supported_models(self):
            return [ModelInfo(id="fake-model", display_name="Fake", context_window=4096, max_output_tokens=1024)]

    return FakeLLM()


@pytest_asyncio.fixture
async def test_user(db_session):
    from atrium.db.models import UserModel
    user = UserModel(id="test-user-id", email="test@example.com", display_name="Test User")
    db_session.add(user)
    await db_session.flush()
    return user
```

### 21.3 Required Test Suites

| Test file | Tests | Coverage target |
|-----------|-------|-----------------|
| `test_config.py` | Settings loading, env parsing, validation, effective_db_url | 100% |
| `test_security.py` | JWT create/verify, expiry, CSRF create/verify, token hash | 100% |
| `test_circuit_breaker.py` | Closed->Open->HalfOpen->Closed transitions, failure threshold, recovery | 100% |
| `test_rate_limiter.py` | Token consumption, refill, burst limit, exceeded error | 100% |
| `test_idempotency.py` | Same key replay, conflict detection, expiry | 100% |
| `test_context_builder.py` | Normal build, compression trigger, system prompt handling | 90%+ |
| `test_token_counter.py` | tiktoken path, fallback heuristic | 90%+ |
| `test_cache_service.py` | Hit, miss, TTL, stampede protection, per-user isolation | 100% |
| `test_chat_service.py` | Create chat, send message, ownership check, error cases | 90%+ |
| `test_auth_service.py` | OAuth login flow, token refresh, logout, admin check | 90%+ |
| `test_outbox_worker.py` | Event dispatch, retry, DLQ, batch processing | 90%+ |
| `test_llm_providers.py` | DeepSeek mock, OpenAI compat mock, registry | 90%+ |
| `test_oauth_providers.py` | URL generation, token exchange, userinfo parsing | 90%+ |
| `test_api_health.py` | /healthz, /readyz, /version | 100% |
| `test_api_chats.py` | CRUD, auth guard, pagination, archive | 90%+ |
| `test_api_messages.py` | Send, SSE stream, cancel, error handling | 90%+ |
| `test_api_auth.py` | Login redirect, callback, refresh, logout | 80%+ |
| `test_api_admin.py` | Outbox list/retry, admin guard | 90%+ |

---

## 22. Pydantic Schemas (Request/Response)

`atrium/schemas/common.py`:

```python
from pydantic import BaseModel, Field
from typing import Generic, TypeVar, Any

T = TypeVar("T")


class Pagination(BaseModel):
    cursor: str | None = None
    has_more: bool = False
    count: int = 0


class DataResponse(BaseModel, Generic[T]):
    data: T


class ListResponse(BaseModel, Generic[T]):
    data: list[T]
    pagination: Pagination


class ErrorResponse(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
    trace_id: str = ""
```

`atrium/schemas/auth.py`:

```python
from pydantic import BaseModel


class UserResponse(BaseModel):
    id: str
    email: str
    display_name: str
    avatar_url: str | None = None
    role: str
    created_at: str
    last_login_at: str | None = None
```

`atrium/schemas/chat.py`:

```python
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
```

`atrium/schemas/message.py`:

```python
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
    status: str  # "pending"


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
```

`atrium/schemas/system_prompt.py`:

```python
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
```

---

## 23. Deployment Modes

### Mode A: Quickstart (SQLite, no Redis)
```bash
pip install atrium
atrium secrets-generate
# Copy output to .env
export ATRIUM_JWT_SECRET=...
export ATRIUM_CSRF_SECRET=...
export ATRIUM_DEEPSEEK_API_KEY=sk-...
export ATRIUM_GOOGLE_CLIENT_ID=...
export ATRIUM_GOOGLE_CLIENT_SECRET=...
export ATRIUM_GOOGLE_REDIRECT_URI=http://localhost:8000/auth/callback/google
atrium migrate
atrium serve
```

### Mode B: Docker Compose (Postgres + Redis, optional)
```yaml
# docker-compose.yml (reference)
services:
  atrium:
    build: .
    ports: ["8000:8000"]
    env_file: .env
    environment:
      ATRIUM_DB_DRIVER: postgresql
      ATRIUM_DB_HOST: postgres
      ATRIUM_DB_USER: atrium
      ATRIUM_DB_PASSWORD: atrium
      ATRIUM_DB_NAME: atrium
      ATRIUM_REDIS_URL: redis://redis:6379/0
      ATRIUM_CACHE_BACKEND: redis
      ATRIUM_RATE_LIMIT_BACKEND: redis
      ATRIUM_CB_BACKEND: redis
    depends_on:
      postgres:
        condition: service_healthy
      redis:
        condition: service_healthy
    volumes:
      - ./data:/app/data

  postgres:
    image: postgres:16-alpine
    environment:
      POSTGRES_USER: atrium
      POSTGRES_PASSWORD: atrium
      POSTGRES_DB: atrium
    volumes:
      - pgdata:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U atrium"]
      interval: 5s

  redis:
    image: redis:7-alpine
    healthcheck:
      test: ["CMD", "redis-cli", "ping"]
      interval: 5s
    volumes:
      - redisdata:/data

volumes:
  pgdata:
  redisdata:
```

### Mode C: Behind Reverse Proxy
```
# Caddyfile snippet
atrium.example.com {
    reverse_proxy localhost:8000
    encode gzip
}
```

---

## 24. Implementation Checklist

| # | Task | Dependencies | Acceptance Criteria |
|---|------|-------------|---------------------|
| 1 | Create project skeleton (`pyproject.toml`, dirs) | — | Structure exists, imports work |
| 2 | Implement `config.py` (Settings) | 1 | All env vars load, `config_check` passes |
| 3 | Implement `db/session.py` + `db/base.py` | 2 | SQLite engine creates, connects |
| 4 | Implement all `db/models.py` | 3 | Tables create via `Base.metadata.create_all` |
| 5 | Create Alembic migrations 001-010 | 4 | `alembic upgrade head` succeeds |
| 6 | Implement `core/security.py` | 2 | JWT roundtrip, CSRF verify |
| 7 | Implement `oauth/google.py`, `oauth/github.py` | 2 | Token exchange mock works |
| 8 | Implement auth routes + middleware | 6,7 | Login, callback, refresh, logout |
| 9 | Implement `llm/base.py` + types | — | Interface compiles |
| 10 | Implement `llm/deepseek.py` | 9 | Mock test with fake HTTP |
| 11 | Implement `llm/openai_compat.py` | 9 | Mock test with fake HTTP |
| 12 | Implement `llm/registry.py` | 10,11 | Register/get works |
| 13 | Implement `services/token_counter.py` | — | Counts tokens for test messages |
| 14 | Implement `services/context_builder.py` | 13 | Builds context window, compresses |
| 15 | Implement `reliability/circuit_breaker.py` | — | State transitions testable |
| 16 | Implement `reliability/rate_limiter.py` | 2 | Token bucket consumption testable |
| 17 | Implement `reliability/idempotency.py` | 4 | Replay + conflict detection |
| 18 | Implement `reliability/retry.py` | — | Decorator retries on failure |
| 19 | Implement `services/cache_service.py` | 2 | In-memory LRU, stampede protection |
| 20 | Implement `outbox/model.py` | 4 | Model uses existing table |
| 21 | Implement `outbox/worker.py` | 20 | Worker picks up, dispatches, DLQs |
| 22 | Implement `events/handlers.py` | 21 | Register + handle events |
| 23 | Implement `api/deps.py` | 4,6 | User dependency, admin guard |
| 24 | Implement `api/routes/health.py` | 1 | /healthz, /readyz, /version |
| 25 | Implement `api/routes/chats.py` | 8,14 | CRUD, pagination, ownership |
| 26 | Implement `api/routes/messages.py` | 8,14-19 | Send, list, SSE stream, cancel |
| 27 | Implement `api/routes/admin.py` | 8,21 | Outbox list, retry, stats |
| 28 | Implement `services/chat_service.py` | 14-19,21 | Full chat orchestration |
| 29 | Implement SSE protocol in message routes | 26 | Correct events, heartbeat, cancel on disconnect |
| 30 | Implement `api/middleware.py` (auth, trace, idempotency) | 8,17 | Middleware chain works |
| 31 | Implement `logging.py` | 2 | structlog JSON output |
| 32 | Implement `observability/metrics.py` | 2 | /metrics endpoint |
| 33 | Implement `main.py` (app assembly) | 23-32 | Uvicorn starts, routes respond |
| 34 | Implement CLI (`cli/main.py`) | 2,4 | All commands functional |
| 35 | Write tests for `config.py` | 2 | 100% |
| 36 | Write tests for `security.py` | 6 | 100% |
| 37 | Write tests for `circuit_breaker.py` | 15 | 100% |
| 38 | Write tests for `rate_limiter.py` | 16 | 100% |
| 39 | Write tests for `idempotency.py` | 17 | 100% |
| 40 | Write tests for `context_builder.py` | 14 | 90%+ |
| 41 | Write tests for `token_counter.py` | 13 | 90%+ |
| 42 | Write tests for `cache_service.py` | 19 | 100% |
| 43 | Write tests for `chat_service.py` | 28 | 90%+ |
| 44 | Write tests for `auth_service.py` | 8 | 90%+ |
| 45 | Write tests for `outbox_worker.py` | 21 | 90%+ |
| 46 | Write tests for `llm_providers.py` | 10,11,12 | 90%+ |
| 47 | Write tests for `oauth_providers.py` | 7 | 90%+ |
| 48 | Write API integration tests | 24-27 | 90%+ |
| 49 | Write `Dockerfile` | 33 | Builds, runs |
| 50 | Write `docker-compose.yml` | 49 | Up + healthy |
| 51 | Write `README.md` | — | Quick start, docs link |
| 52 | Write `.env.example` | 2 | Complete |
| 53 | Write `pyproject.toml` | 1 | Dependencies pinned |
| 54 | Run full test suite | 35-48 | All pass, >=80% coverage |
| 55 | Run `atrium config check` | 2 | Passes |
| 56 | Integration smoke test (sqlite mode) | 54 | Full flow: login->chat->stream |
| 57 | Integration smoke test (postgres mode) | 54 | Full flow with Postgres |
| 58 | Deduplication check | 17 | Idempotency key replay returns cached |

---

## 25. Appendices

### A: .env.example
Already included in Section 4.

### B: pyproject.toml

```toml
[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[project]
name = "atrium"
version = "0.1.0"
description = "Self-hosted async AI chat backend"
readme = "README.md"
requires-python = ">=3.11,<3.14"
license = {text = "MIT"}
classifiers = [
    "Development Status :: 3 - Alpha",
    "Intended Audience :: Developers",
    "License :: OSI Approved :: MIT License",
    "Programming Language :: Python :: 3.11",
    "Programming Language :: Python :: 3.12",
    "Programming Language :: Python :: 3.13",
]

dependencies = [
    "fastapi>=0.115,<1.0",
    "uvicorn[standard]>=0.30",
    "sqlalchemy[asyncio]>=2.0.30,<3.0",
    "aiosqlite>=0.20",
    "asyncpg>=0.29",
    "pydantic>=2.6,<3.0",
    "pydantic-settings>=2.2,<3.0",
    "httpx>=0.27,<1.0",
    "authlib>=1.3",
    "PyJWT>=2.8,<3.0",
    "structlog>=24.0",
    "typer>=0.12",
    "alembic>=1.13",
    "tiktoken>=0.7",
]

[project.optional-dependencies]
redis = ["redis>=5.0"]
metrics = ["prometheus-client>=0.20"]
dev = [
    "pytest>=8.0",
    "pytest-asyncio>=0.23",
    "pytest-cov>=5.0",
    "httpx>=0.27",
    "testcontainers>=4.6",
]

[project.scripts]
atrium = "atrium.cli.main:app"

[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]
```

### C: Dockerfile

```dockerfile
FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml .
RUN pip install --no-cache-dir .

COPY alembic.ini .
COPY alembic/ alembic/
COPY atrium/ atrium/

RUN mkdir -p /app/data

EXPOSE 8000
CMD ["atrium", "serve"]
```

### D: Docker Compose
Already included in Section 23, Mode B.

### E: Caddyfile Snippet
Already included in Section 23, Mode C.

### F: SSE Event JSON Schemas

```
event: token
data: {"token": "He", "index": 0}

event: thinking
data: {"content": "Let me think..."}

event: usage
data: {"prompt_tokens": 150, "completion_tokens": 80}

event: done
data: {"total_tokens": 230, "finish_reason": "stop"}

event: error
data: {"code": "LLM_UPSTREAM_ERROR", "message": "Connection refused"}

event: cancelled
data: {}

event: heartbeat
data: {}
```

### G: Lua Script — Redis Token Bucket

```lua
-- KEYS[1] = bucket key (e.g. "ratelimit:chat:send:user123")
-- ARGV[1] = tokens requested (typically 1)
-- ARGV[2] = rate per second
-- ARGV[3] = capacity (burst)
-- ARGV[4] = current timestamp (seconds as float)
-- Returns: {allowed: 0|1, retry_after_seconds: float}

local key = KEYS[1]
local requested = tonumber(ARGV[1])
local rate = tonumber(ARGV[2])
local capacity = tonumber(ARGV[3])
local now = tonumber(ARGV[4])

local tokens = redis.call("HGET", key, "tokens")
local last_refill = redis.call("HGET", key, "last_refill")

if not tokens then
    tokens = capacity
    last_refill = now
else
    tokens = tonumber(tokens)
    last_refill = tonumber(last_refill)
    local elapsed = now - last_refill
    tokens = math.min(capacity, tokens + elapsed * rate)
end

if tokens >= requested then
    tokens = tokens - requested
    redis.call("HSET", key, "tokens", tokens, "last_refill", now)
    redis.call("EXPIRE", key, 60)
    return {1, 0}
else
    local retry_after = (requested - tokens) / rate
    redis.call("HSET", key, "tokens", tokens, "last_refill", now)
    redis.call("EXPIRE", key, 60)
    return {0, retry_after}
end
```

### H: Lua Script — Redis Circuit Breaker

```lua
-- KEYS[1] = base key (e.g. "cb:deepseek-chat")
-- ARGV[1] = action: "can_call" | "record_success" | "record_failure"
-- ARGV[2] = failure_threshold
-- ARGV[3] = recovery_timeout_s
-- ARGV[4] = half_open_max_calls
-- Returns: {allowed: 0|1, state: "closed"|"open"|"half_open"}

local base = KEYS[1]
local action = ARGV[1]
local threshold = tonumber(ARGV[2])
local recovery = tonumber(ARGV[3])
local max_half = tonumber(ARGV[4])

local state = redis.call("HGET", base, "state") or "closed"
local failures = tonumber(redis.call("HGET", base, "failures") or "0")
local opened_at = tonumber(redis.call("HGET", base, "opened_at") or "0")
local half_open_count = tonumber(redis.call("HGET", base, "half_open_count") or "0")

if action == "can_call" then
    local now = tonumber(ARGV[5])
    if state == "open" then
        if now - opened_at >= recovery then
            state = "half_open"
            redis.call("HSET", base, "state", "half_open")
        else
            return {0, "open"}
        end
    end
    if state == "half_open" then
        if half_open_count >= max_half then
            return {0, "half_open"}
        end
        redis.call("HINCRBY", base, "half_open_count", 1)
        return {1, state}
    end
    return {1, state}

elseif action == "record_success" then
    redis.call("HSET", base, "state", "closed", "failures", 0, "opened_at", 0, "half_open_count", 0)
    return {1, "closed"}

elseif action == "record_failure" then
    failures = failures + 1
    redis.call("HSET", base, "failures", failures)
    if failures >= threshold then
        local now = tonumber(ARGV[5])
        redis.call("HSET", base, "state", "open", "opened_at", now, "half_open_count", 0)
        return {0, "open"}
    end
    return {1, state}

elseif action == "record_half_open_release" then
    if half_open_count > 0 then
        redis.call("HINCRBY", base, "half_open_count", -1)
    end
    return {1, state}
end
```

### I: Error Code → HTTP Status Mapping

| Code | HTTP | HTTP Text |
|------|------|-----------|
| `AUTH_REQUIRED` | 401 | Unauthorized |
| `AUTH_INVALID` | 401 | Unauthorized |
| `AUTH_FORBIDDEN` | 403 | Forbidden |
| `AUTH_CSRF_MISMATCH` | 403 | Forbidden |
| `RATE_LIMITED` | 429 | Too Many Requests |
| `IDEMPOTENCY_CONFLICT` | 409 | Conflict |
| `VALIDATION_ERROR` | 422 | Unprocessable Entity |
| `NOT_FOUND` | 404 | Not Found |
| `CHAT_NOT_FOUND` | 404 | Not Found |
| `MESSAGE_NOT_FOUND` | 404 | Not Found |
| `CHAT_ARCHIVED` | 400 | Bad Request |
| `MAX_CHATS_REACHED` | 400 | Bad Request |
| `MAX_MESSAGES_REACHED` | 400 | Bad Request |
| `PROMPT_IN_USE` | 409 | Conflict |
| `LLM_TIMEOUT` | 504 | Gateway Timeout |
| `LLM_UPSTREAM_ERROR` | 502 | Bad Gateway |
| `LLM_CONTENT_FILTERED` | 400 | Bad Request |
| `LLM_TOKEN_LIMIT` | 400 | Bad Request |
| `LLM_PROVIDER_UNAVAILABLE` | 503 | Service Unavailable |
| `CIRCUIT_OPEN` | 503 | Service Unavailable |
| `STREAM_NOT_FOUND` | 404 | Not Found |
| `STREAM_ALREADY_CANCELLED` | 409 | Conflict |
| `INTERNAL_ERROR` | 500 | Internal Server Error |

### J: Directory Tree (Complete)

```
atrium/
├── pyproject.toml
├── .env.example
├── alembic.ini
├── docker-compose.yml
├── Dockerfile
├── README.md
├── alembic/
│   └── versions/
│       ├── 001_initial_users.py
│       ├── 002_initial_chats.py
│       ├── 003_add_refresh_tokens.py
│       ├── 004_add_outbox.py
│       ├── 005_add_idempotency.py
│       ├── 006_add_audit_log.py
│       ├── 007_add_message_model_column.py
│       ├── 008_add_message_completed_at.py
│       ├── 009_add_indexes_perf.py
│       └── 010_add_chat_token_total.py
├── atrium/
│   ├── __init__.py
│   ├── main.py
│   ├── config.py
│   ├── logging.py
│   ├── api/
│   │   ├── __init__.py
│   │   ├── deps.py
│   │   ├── errors.py
│   │   ├── middleware.py
│   │   └── routes/
│   │       ├── __init__.py
│   │       ├── health.py
│   │       ├── auth.py
│   │       ├── chats.py
│   │       ├── messages.py
│   │       └── admin.py
│   ├── core/
│   │   ├── __init__.py
│   │   └── security.py
│   ├── db/
│   │   ├── __init__.py
│   │   ├── base.py
│   │   ├── session.py
│   │   └── models.py
│   ├── schemas/
│   │   ├── __init__.py
│   │   ├── common.py
│   │   ├── auth.py
│   │   ├── chat.py
│   │   ├── message.py
│   │   └── system_prompt.py
│   ├── services/
│   │   ├── __init__.py
│   │   ├── chat_service.py
│   │   ├── context_builder.py
│   │   ├── token_counter.py
│   │   ├── cache_service.py
│   │   └── audit_service.py
│   ├── llm/
│   │   ├── __init__.py
│   │   ├── base.py
│   │   ├── registry.py
│   │   ├── deepseek.py
│   │   └── openai_compat.py
│   ├── reliability/
│   │   ├── __init__.py
│   │   ├── circuit_breaker.py
│   │   ├── rate_limiter.py
│   │   ├── idempotency.py
│   │   └── retry.py
│   ├── outbox/
│   │   ├── __init__.py
│   │   ├── worker.py
│   │   └── model.py
│   ├── events/
│   │   ├── __init__.py
│   │   └── handlers.py
│   ├── oauth/
│   │   ├── __init__.py
│   │   ├── base.py
│   │   ├── google.py
│   │   └── github.py
│   ├── cli/
│   │   ├── __init__.py
│   │   └── main.py
│   └── observability/
│       ├── __init__.py
│       ├── logging_config.py
│       └── metrics.py
└── tests/
    ├── __init__.py
    ├── conftest.py
    ├── unit/
    │   ├── test_config.py
    │   ├── test_security.py
    │   ├── test_circuit_breaker.py
    │   ├── test_rate_limiter.py
    │   ├── test_idempotency.py
    │   ├── test_context_builder.py
    │   ├── test_token_counter.py
    │   ├── test_cache_service.py
    │   ├── test_llm_providers.py
    │   └── test_oauth_providers.py
    └── integration/
        ├── test_chat_service.py
        ├── test_auth_service.py
        ├── test_outbox_worker.py
        ├── test_api_health.py
        ├── test_api_chats.py
        ├── test_api_messages.py
        ├── test_api_auth.py
        └── test_api_admin.py
```

### K: Future Extensions (non-binding, for roadmap)

- RAG with pgvector / Qdrant
- WebSocket transport for bidirectional features
- Multi-tenant org accounts
- Plugin system for custom providers/handlers
- Local model adapters (llama.cpp, MLX)
- Admin web UI
- Conversation branching/forks
- Semantic caching (embedding similarity)
- Multi-provider fallback chains
- Prompt versioning and A/B testing

---

## 26. References

| Concept | Reference |
|---------|-----------|
| Outbox Pattern | https://microservices.io/patterns/data/transactional-outbox.html |
| Circuit Breaker | https://martinfowler.com/bliki/CircuitBreaker.html |
| Token Bucket | https://en.wikipedia.org/wiki/Token_bucket |
| SSE | https://html.spec.whatwg.org/multipage/server-sent-events.html |
| PKCE | https://oauth.net/2/pkce/ |
| JWT Best Practices | https://datatracker.ietf.org/doc/html/rfc8725 |
| SQLAlchemy 2.0 Async | https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html |
| FastAPI Lifespan | https://fastapi.tiangolo.com/advanced/events/ |

---
