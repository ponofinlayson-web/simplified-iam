"""Application settings (pydantic-settings, SIA_* env aliases)."""

from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

APP_NAME_ENV = "SIA_APP_NAME"
DEFAULT_SECRET = "dev-only-insecure-secret-change-me"
DEFAULT_COOKIE = "sia_session"


class Settings(BaseSettings):
    """Runtime configuration for Simplified-IAM."""

    model_config = SettingsConfigDict(env_prefix="SIA_", env_file=".env", extra="ignore")

    app_name: str = "Simplified-IAM"
    env: str = Field(default="dev", alias="ENV")
    database_url: str = "sqlite+aiosqlite:///./data/simplified-iam.db"
    secret_key: str = DEFAULT_SECRET
    session_cookie: str = DEFAULT_COOKIE
    session_lifetime_minutes: int = 60 * 12
    max_login_attempts: int = 5
    lockout_duration_minutes: int = 15
    scheduler_enabled: bool = True
    scheduler_tick_seconds: int = 30
    delete_guard_percent: int = 10
    allow_private_urls: bool = False
    max_upload_mb: int = 50
    bootstrap_admin_username: str = "admin"
    bootstrap_admin_password: str | None = None
    cors_origins: list[str] = Field(default_factory=list)
    trusted_hosts: list[str] = Field(default_factory=list)
    frontend_dist: str = "../frontend/dist"

    @field_validator("database_url")
    @classmethod
    def _sqlite_path(cls, value: str) -> str:
        if value.startswith("sqlite"):
            path = value.split("///", 1)[1]
            if path and path != ":memory:":
                Path(path).parent.mkdir(parents=True, exist_ok=True)
            return value
        return value

    def validate_secrets(self) -> None:
        """Fail fast on insecure defaults outside development."""
        issues: list[str] = []
        if self.env not in {"dev", "test"}:
            if self.secret_key == DEFAULT_SECRET:
                issues.append("SIA_SECRET_KEY must be set to a strong random value in production")
            if not self.bootstrap_admin_password and not self._admin_exists_hint():
                issues.append(
                    "SIA_BOOTSTRAP_ADMIN_PASSWORD must be set (or create the first admin via setup)"
                )
        if self.secret_key == DEFAULT_SECRET and self.env == "dev":
            issues.clear()
        if issues:
            raise RuntimeError("Invalid configuration: " + "; ".join(issues))

    def _admin_exists_hint(self) -> bool:
        return True

    @property
    def is_production(self) -> bool:
        return self.env not in {"dev", "test"}

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    """Return the cached settings instance."""
    return Settings()


def generate_secret(nbytes: int = 32) -> str:
    """Generate a URL-safe random secret."""
    return secrets.token_urlsafe(nbytes)
