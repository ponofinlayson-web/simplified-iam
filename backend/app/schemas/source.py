"""Pydantic contracts for sources, files and correlation."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.source import SOURCE_TYPES

ALLOWED_DELIMITERS = {",", ";", "\t", "|"}
ALLOWED_ENCODINGS = {"utf-8", "utf-8-sig", "latin-1", "cp1252"}
ACCOUNT_FIELDS = (
    "native_id",
    "account_name",
    "display_name",
    "email",
    "manager",
    "department",
    "title",
    "location",
)
IDENTITY_FIELDS = (
    "username",
    "email",
    "display_name",
    "first_name",
    "last_name",
    "department",
    "title",
    "location",
)


class CorrelationCriterion(BaseModel):
    """One ordered correlation rule: account attribute ↔ identity attribute."""

    account_attr: str = Field(min_length=1, max_length=64)
    identity_attr: str = Field(min_length=1, max_length=64)
    ignore_case: bool = True


class AttributeMapping(BaseModel):
    """Identity attribute ← source attribute, with an optional transform."""

    identity_attr: str = Field(min_length=1, max_length=64)
    source_attr: str = Field(min_length=1, max_length=64)
    transform: str = Field(default="none", pattern=r"^(none|lower|upper|trim)$")


class SchemaAttribute(BaseModel):
    """One account-schema attribute definition."""

    name: str = Field(min_length=1, max_length=64)
    type: str = Field(default="string", pattern=r"^(string|number|boolean|date|json)$")
    is_entitlement: bool = False
    is_multi_valued: bool = False


class FileMapping(BaseModel):
    """File column → account field mapping."""

    native_id: str = Field(min_length=1, max_length=64)
    account_name: str | None = None
    display_name: str | None = None
    email: str | None = None
    manager: str | None = None
    department: str | None = None
    title: str | None = None
    location: str | None = None
    entitlements: list[str] = Field(default_factory=list)


class DelimitedFileConfig(BaseModel):
    """Connector configuration for delimited-file sources."""

    delimiter: str = ","
    has_header: bool = True
    encoding: str = "utf-8"
    skip_lines: int = Field(default=0, ge=0, le=1000)
    comment_char: str | None = "#"
    multi_value_sep: str = ";"
    columns: list[str] = Field(default_factory=list)
    mapping: FileMapping

    @field_validator("delimiter")
    @classmethod
    def _delimiter(cls, value: str) -> str:
        if value not in ALLOWED_DELIMITERS:
            raise ValueError("delimiter must be one of ',', ';', '\\t', '|'")
        return value

    @field_validator("encoding")
    @classmethod
    def _encoding(cls, value: str) -> str:
        if value.lower() not in ALLOWED_ENCODINGS:
            raise ValueError("unsupported encoding")
        return value.lower()

    @field_validator("multi_value_sep")
    @classmethod
    def _sep(cls, value: str) -> str:
        if len(value) != 1:
            raise ValueError("multi_value_sep must be a single character")
        return value

    @field_validator("comment_char")
    @classmethod
    def _comment(cls, value: str | None) -> str | None:
        if value is not None and len(value) != 1:
            raise ValueError("comment_char must be a single character")
        return value


LDAP_SCOPES = ("subtree", "one", "base")
LDAP_ACCOUNT_ATTRS = ("sAMAccountName", "uid", "userPrincipalName", "mail", "cn")
DEFAULT_LDAP_FILTER = "(&(objectClass=person)(objectCategory=person))"
FALLBACK_LDAP_FILTER = "(objectClass=person)"


class LDAPConfig(BaseModel):
    """Connector configuration for LDAP v3 / Active Directory sources."""

    url: str | None = Field(default=None, max_length=512)
    host: str | None = Field(default=None, max_length=255)
    port: int | None = Field(default=None, ge=1, le=65535)
    use_tls: bool = False
    start_tls: bool = False
    tls_ca_pem: str | None = Field(default=None, max_length=64 * 1024)
    tls_verify: bool = True
    bind_dn: str = Field(min_length=1, max_length=512)
    base_dn: str = Field(min_length=1, max_length=512)
    scope: str = "subtree"
    filter: str = DEFAULT_LDAP_FILTER
    page_size: int = Field(default=1000, ge=1, le=10000)
    account_attr: str = "sAMAccountName"
    entitlements_attr: str = "memberOf"
    group_base_dn: str | None = None
    group_filter: str = "(objectClass=group)"
    group_member_attr: str = "member"
    ignore_bind_account: bool = True
    pta_username_attr: str | None = Field(default=None, max_length=255)

    @field_validator("scope")
    @classmethod
    def _scope(cls, value: str) -> str:
        if value not in LDAP_SCOPES:
            raise ValueError(f"scope must be one of {LDAP_SCOPES}")
        return value

    @field_validator("url")
    @classmethod
    def _url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        if not text.lower().startswith(("ldap://", "ldaps://")):
            raise ValueError("url must start with ldap:// or ldaps://")
        return text

    @model_validator(mode="after")
    def _require_endpoint(self) -> LDAPConfig:
        if not self.url and not self.host:
            raise ValueError("Either 'url' or 'host' is required")
        if self.start_tls and self.resolved_tls():
            raise ValueError(
                "start_tls cannot be combined with ldaps:// or use_tls; "
                "use StartTLS on an ldap:// URL or use LDAPS, not both"
            )
        return self

    @property
    def encryption_mode(self) -> str:
        """``ldaps`` | ``starttls`` | ``plain`` — used by badges, guards and warnings."""
        if self.resolved_tls():
            return "ldaps"
        if self.start_tls:
            return "starttls"
        return "plain"

    def warnings(self) -> list[str]:
        """Non-fatal configuration warnings surfaced by validate() and audit details."""
        messages: list[str] = []
        if self.resolved_tls() or self.start_tls:
            if not self.tls_verify:
                messages.append(
                    "TLS certificate verification disabled — the directory identity is not "
                    "authenticated (demo only; never use in production)"
                )
        elif self.encryption_mode == "plain":
            messages.append(
                "Connection is not encrypted (no StartTLS, no LDAPS); credentials and directory "
                "data travel in clear text"
            )
        return messages

    def check_transport_allowed(self, *, env: str, allow_plaintext: bool) -> None:
        """Reject plaintext LDAP in production unless explicitly allowed (fail closed)."""
        if self.encryption_mode != "plain":
            return
        if env.lower() == "production" and not allow_plaintext:
            raise ValueError(
                "Plaintext LDAP is not allowed in production. Enable StartTLS or use ldaps:// "
                "(or set SIA_LDAP_ALLOW_PLAINTEXT=true for a non-production-grade setup)."
            )

    def resolved_host(self) -> str:
        """Host to connect to (URL wins, then explicit host)."""
        if self.url:
            parsed = urlparse(self.url)
            return parsed.hostname or ""
        return self.host or ""

    def resolved_port(self) -> int:
        """Effective port: explicit port, then the URL port, then the scheme default."""
        if self.port:
            return self.port
        if self.url:
            parsed = urlparse(self.url)
            if parsed.port:
                return int(parsed.port)
            return 636 if self.url.lower().startswith("ldaps://") else 389
        return 636 if self.use_tls else 389

    def resolved_tls(self) -> bool:
        """True when the connection must be TLS."""
        return self.use_tls or bool(self.url and self.url.lower().startswith("ldaps://"))

    def effective_filter(self) -> str:
        """Configured filter, defaulting to the person filter for plain LDAP."""
        return self.filter.strip() or FALLBACK_LDAP_FILTER


class SourceBase(BaseModel):
    """Fields shared by source create and update."""

    name: str = Field(min_length=1, max_length=255)
    description: str | None = None
    source_type: str = Field(
        default="delimited_file", pattern=r"^(delimited_file|ldap|entra|web_api)$"
    )
    owner_identity_id: int | None = None
    is_authoritative: bool = False
    is_active: bool = True
    connector_config: dict[str, Any] = Field(default_factory=dict)
    connector_secret: str | None = Field(default=None, max_length=4096)
    account_schema: list[SchemaAttribute] = Field(default_factory=list)
    correlation_config: list[CorrelationCriterion] = Field(default_factory=list)
    sync_interval_minutes: int | None = Field(default=None, ge=5, le=60 * 24 * 30)
    delete_guard_percent: int = Field(default=10, ge=0, le=100)

    @field_validator("source_type")
    @classmethod
    def _source_type(cls, value: str) -> str:
        if value not in SOURCE_TYPES:
            raise ValueError(f"source_type must be one of {SOURCE_TYPES}")
        return value

    @model_validator(mode="after")
    def _validate_connector(self) -> SourceBase:
        if self.source_type == "delimited_file":
            DelimitedFileConfig.model_validate(self.connector_config)
        elif self.source_type == "ldap":
            LDAPConfig.model_validate(self.connector_config)
        return self


class SourceCreate(SourceBase):
    """Create payload for a source."""


class SourceUpdate(BaseModel):
    """Partial update payload for a source."""

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    owner_identity_id: int | None = None
    is_authoritative: bool | None = None
    is_active: bool | None = None
    connector_config: dict[str, Any] | None = None
    connector_secret: str | None = Field(default=None, max_length=4096)
    account_schema: list[SchemaAttribute] | None = None
    correlation_config: list[CorrelationCriterion] | None = None
    sync_interval_minutes: int | None = Field(default=None, ge=5, le=60 * 24 * 30)
    delete_guard_percent: int | None = Field(default=None, ge=0, le=100)
    source_type: str | None = None

    @model_validator(mode="after")
    def _validate_connector(self) -> SourceUpdate:
        if self.connector_config is not None:
            if self.source_type in (None, "delimited_file"):
                DelimitedFileConfig.model_validate(self.connector_config)
            elif self.source_type == "ldap":
                LDAPConfig.model_validate(self.connector_config)
        return self


class SourceOut(BaseModel):
    """Source representation returned by the API (secret never included)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None = None
    source_type: str
    owner_identity_id: int | None = None
    is_authoritative: bool
    is_active: bool
    connector_config: dict[str, Any]
    account_schema: list[dict[str, Any]]
    correlation_config: list[dict[str, Any]]
    sync_interval_minutes: int | None
    next_sync_at: datetime | None = None
    last_sync_at: datetime | None = None
    delete_guard_percent: int
    has_secret: bool
    created_at: datetime | None = None
    updated_at: datetime | None = None
    account_count: int = 0
    entitlement_count: int = 0
    identity_profile_id: int | None = None


class SourceList(BaseModel):
    """Paginated source list."""

    items: list[SourceOut]
    total: int


class PreviewRequest(BaseModel):
    """Optional preview options (columns/mapping hints)."""

    delimiter: str | None = None
    has_header: bool | None = None
    skip_lines: int | None = None
    encoding: str | None = None
    limit: int = Field(default=20, ge=1, le=200)


class PreviewRecord(BaseModel):
    """One mapped preview row."""

    native_id: str | None
    account_name: str | None
    display_name: str | None
    email: str | None
    manager: str | None
    department: str | None
    title: str | None
    location: str | None
    entitlements: list[str]
    attributes: dict[str, Any]


class PreviewOut(BaseModel):
    """Preview response: detected columns, row count and mapped sample records."""

    columns: list[str]
    row_count: int
    preview: list[PreviewRecord]
    delimiter: str
    has_header: bool


class UncorrelatedAccount(BaseModel):
    """Account that has not been linked to an identity."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    source_id: int
    native_id: str
    account_name: str | None
    display_name: str | None
    email: str | None
    is_active: bool
    last_seen_at: datetime | None = None


class LinkRequest(BaseModel):
    """Manual link payload."""

    identity_id: int


class AccountOut(BaseModel):
    """Account representation."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    source_id: int
    native_id: str
    account_name: str | None
    display_name: str | None
    email: str | None
    is_active: bool
    is_orphan: bool
    identity_id: int | None
    last_seen_at: datetime | None = None
    entitlements: list[str] = Field(default_factory=list)
