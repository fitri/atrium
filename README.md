# Atrium

Self-hosted async AI chat backend built on FastAPI.

## Features

- Streaming chat completions via SSE (Server-Sent Events)
- OAuth authentication (Google, GitHub) with JWT + CSRF
- Pluggable LLM providers (DeepSeek, OpenAI-compatible)
- Circuit breaker pattern for LLM reliability
- Token bucket rate limiting (in-memory or Redis)
- Idempotency key support (safe retries)
- Outbox pattern for reliable event processing
- LRU response caching with stampede protection
- Context window management with automatic compression
- Structured JSON logging (structlog)
- Prometheus metrics (optional)
- CLI admin tools
- SQLite (default) or PostgreSQL

## Quick Start

```bash
# 1. Generate secrets
atrium secrets-generate

# 2. Create .env file with generated secrets + provider config
cat > .env << EOF
ATRIUM_JWT_SECRET=<generated>
ATRIUM_CSRF_SECRET=<generated>
ATRIUM_DEEPSEEK_API_KEY=sk-your-key
ATRIUM_GOOGLE_CLIENT_ID=your-google-client-id
ATRIUM_GOOGLE_CLIENT_SECRET=your-google-client-secret
ATRIUM_GOOGLE_REDIRECT_URI=http://localhost:8000/auth/callback/google
EOF

# 3. Run migrations
atrium migrate

# 4. Start server
atrium serve
```

## API Overview

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | /healthz | No | Liveness probe |
| GET | /readyz | No | Readiness check |
| GET | /version | No | App version |
| GET | /auth/login/{provider} | No | Start OAuth flow |
| GET | /auth/callback/{provider} | No | OAuth callback |
| POST | /auth/logout | Yes | Invalidate session |
| POST | /auth/refresh | Refresh cookie | Refresh tokens |
| GET | /me | Yes | Current user |
| GET | /chats | Yes | List chats |
| POST | /chats | Yes | Create chat |
| GET | /chats/{id} | Yes | Get chat |
| PATCH | /chats/{id} | Yes | Update chat |
| DELETE | /chats/{id} | Yes | Archive chat |
| GET | /chats/{id}/messages | Yes | List messages |
| POST | /chats/{id}/messages | Yes | Send message |
| GET | /chats/{id}/messages/{id}/stream | Yes | SSE token stream |
| POST | /chats/{id}/messages/{id}/cancel | Yes | Cancel stream |
| GET | /system-prompts | Yes | List prompts |
| GET | /admin/outbox | Admin | Outbox events |
| GET | /metrics | No | Prometheus metrics |

## Docker

```bash
docker compose up -d
```

## CLI Commands

```bash
atrium serve              # Start server
atrium migrate            # Run DB migrations
atrium worker             # Run standalone worker
atrium user-list          # List all users
atrium user-promote       # Promote user to admin
atrium user-deactivate    # Deactivate user
atrium chat-purge         # Archive old chats
atrium config-check       # Validate configuration
atrium secrets-generate   # Generate secrets
atrium backup             # Backup database
atrium restore            # Restore database
```

## Environment Variables

See `.env.example` for the complete reference.

## Architecture

```
Client → FastAPI → Auth (JWT/OAuth) → Rate Limiter → Cache → Circuit Breaker → LLM Provider
                                                                    ↓
                                                              Database (SQLite/Postgres)
                                                                    ↓
                                                              Outbox Worker → Event Handlers
```
