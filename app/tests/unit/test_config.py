import os
import pytest
from atrium.config import Settings


class TestSettings:
    def test_default_values(self):
        s = Settings()
        assert s.app_name == "Atrium"
        assert s.app_version == "0.1.0"
        assert s.debug is False
        assert s.host == "0.0.0.0"
        assert s.port == 8000
        assert s.log_level == "INFO"

    def test_effective_db_url_default_sqlite(self):
        s = Settings()
        assert s.effective_db_url.startswith("sqlite+aiosqlite:///")

    def test_effective_db_url_explicit(self):
        s = Settings(db_url="postgresql+asyncpg://user:pass@host/db")
        assert s.effective_db_url == "postgresql+asyncpg://user:pass@host/db"

    def test_effective_db_url_postgres(self):
        s = Settings(db_driver="postgresql", db_host="pg.example.com", db_port=5432,
                      db_name="atrium", db_user="atrium", db_password="secret")
        expected = "postgresql+asyncpg://atrium:secret@pg.example.com:5432/atrium"
        assert s.effective_db_url == expected

    def test_jwt_secret_ok(self):
        s = Settings(jwt_secret="a" * 32)
        assert s.jwt_secret_ok is True

    def test_jwt_secret_not_ok(self):
        s = Settings(jwt_secret="short")
        assert s.jwt_secret_ok is False

    def test_csrf_secret_ok(self):
        s = Settings(csrf_secret="a" * 32)
        assert s.csrf_secret_ok is True

    def test_cors_origins_parsing(self):
        s = Settings()
        assert s.cors_origins == ["*"]

    def test_env_prefix(self):
        s = Settings()
        assert s.model_config["env_prefix"] == "ATRIUM_"

    def test_admin_default_emails_default(self):
        s = Settings()
        assert s.admin_default_emails == []
