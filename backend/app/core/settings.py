"""Application settings (pydantic-settings, SIA_* env aliases)."""

from __future__ import annotations

import json
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import BeforeValidator, Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

APP_NAME_ENV = "SIA_APP_NAME"
DEFAULT_SECRET = "dev-only-insecure-secret-change-me"
DEFAULT_COOKIE = "sia_session"
DEFAULT_ENTRA_AUTHORITY_TEMPLATE = "https://login.microsoftonline.com/{tenant}/v2.0"


def _blank_to_none(value: object) -> object:
    """Treat an empty env value as None (optional secrets)."""
    if isinstance(value, str) and not value.strip():
        return None
    return value


def _blank_to_default(default: str):
    """Treat an empty env value as "not set" so the field default applies."""

    def _apply(value: object) -> object:
        return default if value is None or (isinstance(value, str) and not value.strip()) else value

    return _apply


def _csv_list(value: object) -> object:
    """Accept ``""``, ``"a,b"`` or a JSON array for list-typed env settings."""
    if not isinstance(value, str):
        return value
    text = value.strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            text = text.strip("[]")
    return [part.strip() for part in text.split(",") if part.strip()]


class Settings(BaseSettings):
    """Runtime configuration for Simplified-IAM."""

    model_config = SettingsConfigDict(env_prefix="SIA_", env_file=".env", extra="ignore")

    app_name: str = Field(default="Simplified-IAM", validation_alias=APP_NAME_ENV)
    env: str = "dev"
    database_url: str = "sqlite+aiosqlite:///./data/simplified-iam.db"
    secret_key: Annotated[str, BeforeValidator(_blank_to_default(DEFAULT_SECRET))] = DEFAULT_SECRET
    session_cookie: str = DEFAULT_COOKIE
    session_lifetime_minutes: int = 60 * 12
    max_login_attempts: int = 5
    lockout_duration_minutes: int = 15
    scheduler_enabled: bool = True
    scheduler_tick_seconds: int = 30
    # Phase J: comma-separated subset of scheduler jobs for dedicated workers (empty = all).
    scheduler_jobs: Annotated[list[str], NoDecode, BeforeValidator(_csv_list)] = Field(
        default_factory=list
    )
    # Phase J: scheduled report runs/files are deleted after this many days.
    report_retention_days: int = 90
    # Phase J2 (1.0.0): production readiness.
    run_migrations: bool = True
    metrics_enabled: bool = True
    metrics_token: Annotated[str | None, BeforeValidator(_blank_to_none)] = None
    hsts_enabled: Annotated[bool | None, BeforeValidator(_blank_to_none)] = None
    pool_size: int = 5
    pool_max_overflow: int = 10
    pool_pre_ping: bool = True
    delete_guard_percent: int = 10
    allow_private_urls: bool = False
    max_upload_mb: int = 50
    ldap_timeout_seconds: int = 10
    ldap_connect_timeout_seconds: int = 5
    ldap_max_pages: int = 1000
    ldap_allow_plaintext: bool = False
    pta_auto_provision: bool = True
    pta_default_role: str = "reviewer"
    # HTTP connectors (Entra / Graph, Web API) and the OIDC token exchange.
    http_timeout_seconds: float = 20.0
    # External base URL of this instance; used to build the default OIDC redirect URL.
    app_base_url: str = "http://localhost:8095"
    # Outbound email (Phase G). When no email_settings row exists and SIA_SMTP_HOST is set, the
    # effective configuration comes from these variables and the UI shows it read-only.
    smtp_enabled: Annotated[bool | None, BeforeValidator(_blank_to_none)] = None
    smtp_host: Annotated[str | None, BeforeValidator(_blank_to_none)] = None
    smtp_port: Annotated[int | None, BeforeValidator(_blank_to_none)] = None
    smtp_security: Annotated[str, BeforeValidator(_blank_to_default("none"))] = "none"
    smtp_auth: Annotated[str, BeforeValidator(_blank_to_default("none"))] = "none"
    smtp_username: Annotated[str | None, BeforeValidator(_blank_to_none)] = None
    smtp_password: Annotated[str | None, BeforeValidator(_blank_to_none)] = None
    smtp_from_email: Annotated[str | None, BeforeValidator(_blank_to_none)] = None
    smtp_from_name: Annotated[str | None, BeforeValidator(_blank_to_none)] = None
    smtp_verify_tls: Annotated[bool, BeforeValidator(_blank_to_default("true"))] = True
    smtp_ca_pem_file: Annotated[str | None, BeforeValidator(_blank_to_none)] = None

    @field_validator("smtp_port")
    @classmethod
    def _smtp_port_range(cls, value: int | None) -> int | None:
        if value is None or 1 <= value <= 65535:
            return value
        raise ValueError("SIA_SMTP_PORT must be between 1 and 65535")

    @field_validator("smtp_security")
    @classmethod
    def _smtp_security_value(cls, value: str) -> str:
        if value not in {"none", "starttls", "ssl"}:
            raise ValueError("SIA_SMTP_SECURITY must be one of none, starttls, ssl")
        return value

    @field_validator("smtp_auth")
    @classmethod
    def _smtp_auth_value(cls, value: str) -> str:
        if value not in {"none", "password"}:
            raise ValueError("SIA_SMTP_AUTH must be one of none, password")
        return value

    @property
    def smtp_ca_pem(self) -> str | None:
        """PEM text read from ``SIA_SMTP_CA_PEM_FILE`` (empty when unset or unreadable)."""
        if not self.smtp_ca_pem_file:
            return None
        try:
            text = Path(self.smtp_ca_pem_file).read_text(encoding="utf-8")
        except OSError:
            return None
        return text if "-----BEGIN" in text else None

    # Microsoft Entra ID single sign-on (independent of an Entra *source*).
    # None = enabled when tenant + client id + secret are present; False forces the flow off
    # without deleting credentials; True still requires them.
    entra_oidc_enabled: Annotated[bool | None, BeforeValidator(_blank_to_none)] = None
    entra_oidc_client_id: Annotated[str | None, BeforeValidator(_blank_to_none)] = None
    entra_oidc_client_secret: Annotated[str | None, BeforeValidator(_blank_to_none)] = None
    entra_oidc_tenant_id: Annotated[str | None, BeforeValidator(_blank_to_none)] = None
    entra_oidc_authority: Annotated[str | None, BeforeValidator(_blank_to_none)] = None
    entra_oidc_redirect_url: Annotated[str | None, BeforeValidator(_blank_to_none)] = None
    entra_oidc_auto_provision: bool = True
    entra_oidc_default_role: str = "reviewer"
    bootstrap_admin_username: str = "admin"
    bootstrap_admin_password: Annotated[str | None, BeforeValidator(_blank_to_none)] = None
    cors_origins: Annotated[list[str], NoDecode, BeforeValidator(_csv_list)] = Field(
        default_factory=list
    )
    trusted_hosts: Annotated[list[str], NoDecode, BeforeValidator(_csv_list)] = Field(
        default_factory=list
    )
    frontend_dist: str = "../frontend/dist"
    # Phase P: evidence files live here (no BLOBs in the DB); the row stores the path + sha256.
    media_dir: str = "./data/media"
    # Phase P: upload guards (the brief's defaults — 200 MB per file, 2 GB per campaign).
    media_max_file_mb: int = 200
    media_max_total_mb: int = 2048

    @field_validator("database_url")
    @classmethod
    def _sqlite_path(cls, value: str) -> str:
        if value.startswith("sqlite"):
            path = value.split("///", 1)[1]
            if path and path != ":memory:":
                Path(path).parent.mkdir(parents=True, exist_ok=True)
            return value
        return value

    def validate_secrets(self, *, admin_exists: bool = False) -> None:
        """Fail fast on insecure defaults outside development."""
        if not self.is_production:
            return
        issues: list[str] = []
        if self.secret_key == DEFAULT_SECRET:
            issues.append("SIA_SECRET_KEY must be set to a strong random value in production")
        if len(self.secret_key) < 16:
            issues.append("SIA_SECRET_KEY must be at least 16 characters")
        if not self.bootstrap_admin_password and not admin_exists:
            issues.append(
                "SIA_BOOTSTRAP_ADMIN_PASSWORD must be set (or create the first admin via setup)"
            )
        if self.bootstrap_admin_password and len(self.bootstrap_admin_password) < 12:
            issues.append("SIA_BOOTSTRAP_ADMIN_PASSWORD must be at least 12 characters")
        if not self.trusted_hosts:
            issues.append("SIA_TRUSTED_HOSTS must be set in production")
        if issues:
            raise RuntimeError("Invalid configuration: " + "; ".join(issues))

    @property
    def entra_oidc_configured(self) -> bool:
        """True when Microsoft single sign-on is switched on and fully configured."""
        if self.entra_oidc_enabled is False:
            return False
        return bool(
            self.entra_oidc_client_id
            and self.entra_oidc_client_secret
            and self.entra_oidc_tenant_id
        )

    def entra_oidc_authority_url(self) -> str:
        """Resolved authority (``{tenant}`` expanded), falling back to the tenant template."""
        template = self.entra_oidc_authority or DEFAULT_ENTRA_AUTHORITY_TEMPLATE
        return template.replace("{tenant}", self.entra_oidc_tenant_id or "").rstrip("/")

    def entra_oidc_redirect_uri(self) -> str:
        """Redirect URI registered on the app registration.

        Defaults to ``{base}/api/auth/entra/callback``.
        """
        if self.entra_oidc_redirect_url:
            return self.entra_oidc_redirect_url
        return f"{self.app_base_url.rstrip('/')}/api/auth/entra/callback"

    def entra_oidc_scope(self) -> str:
        """Scopes requested from the identity provider."""
        return "openid profile email"

    @property
    def is_production(self) -> bool:
        return self.env not in {"dev", "test"}

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def data_dir(self) -> Path:
        """The persistent data directory (SQLite file parent, else ``/app/data``).

        Used for the install-generated secret key and the last-backup manifest copy.
        """
        if self.database_url.startswith("sqlite"):
            path = self.database_url.split("///", 1)[1]
            if path and path != ":memory:":
                return Path(path).parent
        return Path("/app/data")

    @property
    def hsts_on(self) -> bool:
        """Whether to send ``Strict-Transport-Security`` (default: production only)."""
        if self.hsts_enabled is None:
            return self.is_production
        return self.hsts_enabled

    @property
    def password_min_length(self) -> int:
        """Minimum local password length (12 in production, 8 elsewhere)."""
        return 12 if self.is_production else 8


@lru_cache
def get_settings() -> Settings:
    """Return the cached settings instance."""
    return Settings()


def generate_secret(nbytes: int = 32) -> str:
    """Generate a URL-safe random secret."""
    return secrets.token_urlsafe(nbytes)
