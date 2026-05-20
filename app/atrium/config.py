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
