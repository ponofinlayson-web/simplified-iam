"""Pydantic contracts for sources, files and correlation."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.source import SOURCE_TYPES

ALLOWED_DELIMITERS = {",", ";", "\t", "|"}
ALLOWED_ENCODINGS = {"utf-8", "utf-8-sig", "latin-1", "cp1252"}
# Phase I: how ``activity_attribute`` is parsed. ``auto`` tries ISO 8601, ``YYYY-MM-DD``,
# Windows FILETIME (18-digit integer) and Unix seconds.
ACTIVITY_FORMATS = ("auto", "iso8601", "date", "filetime", "unix_seconds")
# Default last-activity attribute per source type (``None``: the administrator picks the column).
DEFAULT_ACTIVITY_ATTRIBUTE: dict[str, str | None] = {
    "delimited_file": None,
    "ldap": None,
    "entra": "lastSignInDateTime",
    "web_api": None,
    "scim": None,
    "google_workspace": "lastLoginTime",
}
DEFAULT_ACTIVITY_FORMAT: dict[str, str] = {
    "delimited_file": "auto",
    "ldap": "auto",
    "entra": "iso8601",
    "web_api": "auto",
    "scim": "auto",
    "google_workspace": "iso8601",
}


def _activity_attribute(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip()
    return text or None


def _activity_format(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip().lower()
    if text not in ACTIVITY_FORMATS:
        raise ValueError(f"activity_format must be one of {ACTIVITY_FORMATS}")
    return text


class ActivityFields(BaseModel):
    """Last-activity attribute and format (Phase I risk signals), shared by every connector.

    Both are optional: an unset attribute means the source carries no activity data and the
    risk engine treats its accounts as *unknown* (never dormant). The per-type default is
    applied when the source is created — see ``default_activity_fields``.
    """

    activity_attribute: str | None = Field(default=None, max_length=255)
    activity_format: str | None = Field(default=None)

    @field_validator("activity_attribute")
    @classmethod
    def _attr(cls, value: str | None) -> str | None:
        return _activity_attribute(value)

    @field_validator("activity_format")
    @classmethod
    def _format(cls, value: str | None) -> str | None:
        return _activity_format(value)


def default_activity_fields(source_type: str) -> dict[str, str | None]:
    """The per-type activity default, merged into a connector config on create (Phase I)."""
    attribute = DEFAULT_ACTIVITY_ATTRIBUTE.get(source_type)
    if attribute is None:
        return {}
    return {
        "activity_attribute": attribute,
        "activity_format": DEFAULT_ACTIVITY_FORMAT.get(source_type, "auto"),
    }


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
    first_name: str | None = None
    last_name: str | None = None
    entitlements: list[str] = Field(default_factory=list)
    # Columns whose loaded values are privileged access. Delimited exports carry access as
    # plain columns; this flag is how a verified export schema marks, per column, that the
    # entitlements it loads are privileged (they drive certification focus and risk signals).
    # Applied at aggregation as a raise-only update: it never un-flags an entitlement.
    privileged_entitlements: list[str] = Field(default_factory=list)
    # Column whose value decides ``is_active``. With ``active_values`` a row is active iff
    # its (normalised) value is listed — an HR ``employment_status`` column; without it the
    # value is read with the usual truthy vocabulary (true/1/yes/active …).
    is_active: str | None = None
    active_values: list[str] = Field(default_factory=list)


class DelimitedFileConfig(ActivityFields):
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


class LDAPConfig(ActivityFields):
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
    # Phase O2: delta aggregation. Off by default for LDAP until the mechanism (DirSync or
    # modifyTimestamp filter) is proven against the directory in question.
    delta_enabled: bool = False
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


ENTRA_GROUP_TYPES = (
    "Security",
    "Microsoft365",
    "Unified",
    "DynamicMembership",
    "MailEnabledSecurity",
)
DEFAULT_ENTRA_GROUP_TYPES = ["Security", "Microsoft365", "Unified"]
DEFAULT_ENTRA_USER_SELECT = (
    "id,userPrincipalName,mail,displayName,givenName,surname,jobTitle,department,"
    "officeLocation,accountEnabled,signInActivity"
)
DEFAULT_GRAPH_BASE = "https://graph.microsoft.com/v1.0"
DEFAULT_ENTRA_AUTHORITY_TEMPLATE = "https://login.microsoftonline.com/{tenant}/v2.0"


class EntraConfig(ActivityFields):
    """Connector configuration for a Microsoft Entra ID source.

    ``authority`` is optional: the real tenant uses
    ``https://login.microsoftonline.com/{tenant}/v2.0`` and a test double overrides it.
    ``{tenant}`` is substituted when present so callers can pass a template.
    """

    tenant_id: str = Field(min_length=1, max_length=255)
    client_id: str = Field(min_length=1, max_length=255)
    domain: str | None = Field(default=None, max_length=255)
    graph_base: str = Field(default=DEFAULT_GRAPH_BASE, max_length=512)
    authority: str | None = Field(default=None, max_length=512)
    page_size: int = Field(default=100, ge=1, le=999)
    include_groups: bool = True
    group_types: list[str] = Field(default_factory=list)
    include_app_roles: bool = True
    include_directory_roles: bool = True
    user_select: str = Field(default=DEFAULT_ENTRA_USER_SELECT, max_length=4096)
    # Phase O2: delta aggregation via the Graph ``/users/delta`` and ``/groups/delta``
    # endpoints. On by default (the Graph delta contract is well defined).
    delta_enabled: bool = True

    @field_validator("tenant_id", "client_id")
    @classmethod
    def _no_whitespace(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("must not be empty")
        if any(character.isspace() for character in text):
            raise ValueError("must not contain whitespace")
        return text

    @field_validator("graph_base", "authority")
    @classmethod
    def _http_url(cls, value: str | None) -> str | None:
        if value is None:
            return value
        text = value.strip().rstrip("/")
        if not text.lower().startswith(("http://", "https://")):
            raise ValueError("must start with http:// or https://")
        return text

    @field_validator("group_types")
    @classmethod
    def _group_types(cls, value: list[str]) -> list[str]:
        """An empty list means "every group type" (no ``$filter`` on ``GET /groups``)."""
        cleaned: list[str] = []
        for item in value:
            text = str(item).strip()
            if text and text not in cleaned:
                cleaned.append(text)
        return cleaned

    @field_validator("user_select")
    @classmethod
    def _user_select(cls, value: str) -> str:
        fields = [field.strip() for field in value.split(",") if field.strip()]
        if not fields:
            raise ValueError("user_select must list at least one field")
        if "id" not in fields:
            raise ValueError("user_select must include 'id'")
        return ",".join(fields)

    @property
    def resolved_authority(self) -> str:
        """Authority base URL with ``{tenant}`` expanded (the v2.0 metadata/issuer base)."""
        template = self.authority or DEFAULT_ENTRA_AUTHORITY_TEMPLATE
        return template.replace("{tenant}", self.tenant_id).rstrip("/")

    def _tenant_base(self) -> str:
        """Tenant base for the ``/oauth2/v2.0/...`` and ``/discovery/v2.0/keys`` endpoints.

        Microsoft publishes the authority as ``…/{tenant}/v2.0`` (OpenID metadata + issuer), but
        the token, authorize and JWKS endpoints live one segment shorter, under the tenant base
        (``…/{tenant}/oauth2/v2.0/…`` and ``…/{tenant}/discovery/v2.0/keys``).
        """
        return self.resolved_authority.removesuffix("/v2.0")

    def token_url(self) -> str:
        """OAuth2 v2.0 token endpoint (client credentials and authorization code)."""
        return f"{self._tenant_base()}/oauth2/v2.0/token"

    def authorize_url(self) -> str:
        """OAuth2 v2.0 authorize endpoint."""
        return f"{self._tenant_base()}/oauth2/v2.0/authorize"

    def openid_configuration_url(self) -> str:
        """OIDC discovery document."""
        return f"{self.resolved_authority}/.well-known/openid-configuration"

    def jwks_url(self) -> str:
        """Default JWKS location (discovery may override it)."""
        return f"{self._tenant_base()}/discovery/v2.0/keys"

    def group_filter(self) -> str | None:
        """``$filter`` for ``GET /groups``, or ``None`` when every group type is wanted."""
        if not self.group_types or set(self.group_types) >= set(ENTRA_GROUP_TYPES):
            return None
        return " or ".join(
            f"groupTypes/any(x:x eq '{group_type}')" for group_type in self.group_types
        )


WEB_API_AUTH_TYPES = ("none", "basic", "bearer", "api_key", "oauth2_client_credentials")
WEB_API_PAGINATION_TYPES = ("none", "limit_offset", "cursor", "next_link", "odata_next_link")
WEB_API_ENTITLEMENT_MODES = ("account_field", "endpoint")
WEB_API_METHODS = ("GET", "POST")
# Account fields a Web API response path can be mapped onto. ``is_active`` is accepted too:
# it lands in the record attributes, which is where the apply pipeline reads the flag from.
WEB_API_FIELD_MAP_TARGETS = (
    "native_id",
    "account_name",
    "display_name",
    "email",
    "manager",
    "department",
    "title",
    "location",
    "first_name",
    "last_name",
    "is_active",
)
WEB_API_MAX_RESPONSE_MB = 50
WEB_API_MAX_PAGES = 200
WEB_API_PREVIEW_ROWS = 10


class WebApiAuth(BaseModel):
    """Outbound authentication for a Web API source.

    Only non-secret values live here. The single secret (bearer token, API key, password or
    OAuth2 client secret) is stored in ``DataSource.connector_secret`` and never in this config.
    """

    model_config = ConfigDict(extra="forbid")

    type: str = Field(
        default="none", pattern=r"^(none|basic|bearer|api_key|oauth2_client_credentials)$"
    )
    username: str | None = Field(default=None, max_length=255)
    header_name: str | None = Field(default=None, max_length=128)
    token_url: str | None = Field(default=None, max_length=512)
    client_id: str | None = Field(default=None, max_length=255)
    scope: str | None = Field(default=None, max_length=1024)
    audience: str | None = Field(default=None, max_length=1024)

    @field_validator("header_name")
    @classmethod
    def _header_name(cls, value: str | None) -> str | None:
        if value is None:
            return value
        text = value.strip()
        if not text:
            return None
        if any(character.isspace() for character in text) or ":" in text:
            raise ValueError("header_name must be a single HTTP header name")
        return text

    @field_validator("token_url")
    @classmethod
    def _token_url(cls, value: str | None) -> str | None:
        if value is None:
            return value
        text = value.strip()
        if not text.lower().startswith(("http://", "https://")):
            raise ValueError("token_url must start with http:// or https://")
        return text

    @model_validator(mode="after")
    def _check_requirements(self) -> WebApiAuth:
        if self.type == "basic" and not (self.username or "").strip():
            raise ValueError("basic auth needs a username")
        if self.type == "api_key" and not self.header_name:
            raise ValueError("api_key auth needs header_name")
        if self.type == "oauth2_client_credentials":
            if not self.token_url:
                raise ValueError("oauth2_client_credentials needs token_url")
            if not (self.client_id or "").strip():
                raise ValueError("oauth2_client_credentials needs client_id")
        return self


class WebApiAccounts(BaseModel):
    """The account aggregation request and its record extraction rules."""

    model_config = ConfigDict(extra="forbid")

    endpoint: str = Field(min_length=1, max_length=2048)
    method: str = Field(default="GET", pattern=r"^(GET|POST)$")
    request_body: dict[str, Any] = Field(default_factory=dict)
    record_path: str = Field(default="", max_length=512)
    field_map: dict[str, str] = Field(default_factory=dict)

    @field_validator("endpoint")
    @classmethod
    def _endpoint(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("endpoint must not be empty")
        if any(character.isspace() for character in text):
            raise ValueError("endpoint must not contain whitespace")
        return text

    @field_validator("field_map")
    @classmethod
    def _field_map(cls, value: dict[str, str]) -> dict[str, str]:
        cleaned: dict[str, str] = {}
        for target, path in value.items():
            target_text = str(target).strip()
            path_text = str(path).strip()
            if not target_text or not path_text:
                continue
            if target_text not in WEB_API_FIELD_MAP_TARGETS:
                raise ValueError(
                    f"field_map target '{target_text}' is not one of "
                    f"{', '.join(WEB_API_FIELD_MAP_TARGETS)}"
                )
            cleaned[target_text] = path_text
        if "native_id" not in cleaned:
            raise ValueError("field_map must map native_id")
        return cleaned


class WebApiEntitlements(BaseModel):
    """How entitlement names are obtained: from an account field, or a catalog endpoint.

    ``mode`` selects the source of the *names* on accounts; ``mode="endpoint"`` additionally
    fetches a catalog that enriches each entitlement with a display name and description, but
    memberships still come from the account field (the apply pipeline is account-driven).
    """

    model_config = ConfigDict(extra="forbid")

    mode: str = Field(default="account_field", pattern=r"^(account_field|endpoint)$")
    field: str | None = Field(default=None, max_length=255)
    separator: str = Field(default="|", max_length=8)
    endpoint: str | None = Field(default=None, max_length=2048)
    record_path: str = Field(default="", max_length=512)
    name_field: str = Field(default="name", max_length=255)
    type_field: str | None = Field(default=None, max_length=255)
    description_field: str | None = Field(default=None, max_length=255)
    type: str = Field(default="role", min_length=1, max_length=64)

    @field_validator("endpoint")
    @classmethod
    def _endpoint(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        if text and any(character.isspace() for character in text):
            raise ValueError("entitlements.endpoint must not contain whitespace")
        return text or None

    @model_validator(mode="after")
    def _check_requirements(self) -> WebApiEntitlements:
        if not self.field:
            raise ValueError("entitlements.field is required (memberships come from accounts)")
        if self.mode == "endpoint" and not self.endpoint:
            raise ValueError("entitlements.mode 'endpoint' needs an endpoint")
        return self


class WebApiPagination(BaseModel):
    """Paging strategy for the accounts (and entitlement catalog) request.

    ``limit_offset`` needs to know whether the offset parameter counts **records**
    (``?limit=100&offset=200``) or **pages** (``?per_page=100&page=3``). ``offset_unit``
    selects the unit and ``offset_start`` the first value sent (0 for record offsets, 1 for
    the usual 1-based page numbering).
    """

    model_config = ConfigDict(extra="forbid")

    type: str = Field(
        default="none", pattern=r"^(none|limit_offset|cursor|next_link|odata_next_link)$"
    )
    page_size: int = Field(default=100, ge=1, le=10_000)
    limit_param: str | None = Field(default=None, max_length=128)
    offset_param: str | None = Field(default=None, max_length=128)
    offset_unit: str = Field(default="records", pattern=r"^(records|pages)$")
    offset_start: int | None = Field(default=None, ge=0, le=100_000)
    cursor_param: str | None = Field(default=None, max_length=128)
    next_link_path: str | None = Field(default=None, max_length=255)
    cursor_path: str | None = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def _check_requirements(self) -> WebApiPagination:
        if self.type == "limit_offset" and not self.offset_param:
            raise ValueError("limit_offset pagination needs offset_param")
        if self.type == "cursor" and not (self.cursor_param and self.cursor_path):
            raise ValueError("cursor pagination needs cursor_param and cursor_path")
        if self.type == "next_link" and not self.next_link_path:
            raise ValueError("next_link pagination needs next_link_path")
        return self

    @property
    def odata_next_link_paths(self) -> tuple[str, ...]:
        """The OData next-link paths tried in order for ``odata_next_link`` paging.

        SAP SuccessFactors (OData v2) publishes ``d.__next``; OData v4 APIs publish
        ``@odata.nextLink``. Both are read from the same page so one preset serves both.
        """
        return ("d.__next", "@odata.nextLink", "__next")

    def offset_value(self, index: int) -> int:
        """The offset parameter value for the zero-based page ``index``."""
        start = self.offset_start
        if self.offset_unit == "pages":
            return (index + 1) if start is None else (start + index)
        return (index * self.page_size) if start is None else (start + index * self.page_size)


class WebApiConfig(ActivityFields):
    """Connector configuration for a generic REST/Web API source."""

    model_config = ConfigDict(extra="forbid")

    base_url: str = Field(min_length=1, max_length=2048)
    auth: WebApiAuth = Field(default_factory=WebApiAuth)
    headers: dict[str, str] = Field(default_factory=dict)
    accounts: WebApiAccounts
    entitlements: WebApiEntitlements | None = None
    pagination: WebApiPagination = Field(default_factory=WebApiPagination)
    allowed_hosts: list[str] = Field(default_factory=list)
    timeout_seconds: float = Field(default=20, ge=1, le=120)
    max_pages: int = Field(default=WEB_API_MAX_PAGES, ge=1, le=10_000)

    @field_validator("base_url")
    @classmethod
    def _base_url(cls, value: str) -> str:
        text = value.strip().rstrip("/")
        if not text.lower().startswith(("http://", "https://")):
            raise ValueError("base_url must start with http:// or https://")
        return text

    @field_validator("headers")
    @classmethod
    def _headers(cls, value: dict[str, str]) -> dict[str, str]:
        cleaned: dict[str, str] = {}
        for name, header_value in value.items():
            text = str(name).strip()
            if not text or ":" in text or any(character.isspace() for character in text):
                raise ValueError(f"invalid header name '{name}'")
            cleaned[text] = str(header_value)
        return cleaned

    @field_validator("allowed_hosts")
    @classmethod
    def _allowed_hosts(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in value:
            text = str(item).strip().lower().strip("/")
            if text and text not in cleaned:
                cleaned.append(text)
        return cleaned

    @property
    def resolved_allowed_hosts(self) -> set[str]:
        """Hosts a ``next_link`` may point at: the base host plus any configured extras."""
        hosts = {urlparse(self.base_url).hostname or ""}
        hosts.update(self.allowed_hosts)
        return {host for host in hosts if host}


# --------------------------------------------------------------------------------------
# Phase O: SCIM 2.0 and Google Workspace
# --------------------------------------------------------------------------------------

SCIM_AUTH_TYPES = ("bearer", "basic", "oauth2_client_credentials")
SCIM_MEMBERSHIP_MODES = ("user_groups", "group_members")
SCIM_ENTERPRISE_SCHEMA = "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User"


def _require_https_or_allow_private(value: str, field: str) -> str:
    """Static https rule for connector URLs (the runtime SSRF guard in ``app.core.net`` adds
    the address checks and honours ``SIA_ALLOW_PRIVATE_URLS``; this keeps a bad scheme from
    being persisted at all)."""
    text = value.strip().rstrip("/")
    if not text.lower().startswith(("http://", "https://")):
        raise ValueError(f"{field} must start with http:// or https://")
    return text


class ScimConfig(ActivityFields):
    """Connector configuration for a SCIM 2.0 source (RFC 7644).

    Only non-secret values live here. The single secret (bearer token, basic password or
    OAuth2 client secret) is stored in ``DataSource.connector_secret`` and never echoed.
    """

    model_config = ConfigDict(extra="forbid")

    base_url: str = Field(min_length=1, max_length=2048)
    auth: WebApiAuth = Field(default_factory=lambda: WebApiAuth(type="bearer"))
    page_size: int = Field(default=100, ge=1, le=1000)
    user_filter: str | None = Field(default=None, max_length=1024)
    group_membership: str = Field(default="user_groups", pattern=r"^(user_groups|group_members)$")
    entitlement_prefix: str = Field(default="scim:group:", max_length=64)
    include_inactive: bool = True
    timeout_seconds: float = Field(default=20, ge=1, le=120)
    allowed_hosts: list[str] = Field(default_factory=list)

    @field_validator("base_url")
    @classmethod
    def _base_url(cls, value: str) -> str:
        return _require_https_or_allow_private(value, "base_url")

    @field_validator("allowed_hosts")
    @classmethod
    def _allowed_hosts(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in value:
            text = str(item).strip().lower().strip("/")
            if text and text not in cleaned:
                cleaned.append(text)
        return cleaned

    @field_validator("auth")
    @classmethod
    def _auth(cls, value: WebApiAuth) -> WebApiAuth:
        if value.type not in SCIM_AUTH_TYPES:
            raise ValueError(f"auth.type must be one of {SCIM_AUTH_TYPES}")
        return value

    @property
    def resolved_allowed_hosts(self) -> set[str]:
        """Hosts a followed link may point at: the base host plus any configured extras."""
        hosts = {urlparse(self.base_url).hostname or ""}
        hosts.update(self.allowed_hosts)
        return {host for host in hosts if host}

    @property
    def _root(self) -> str:
        """The service root without a trailing slash (SCIM resources hang off it directly)."""
        return self.base_url.rstrip("/")

    def users_url(self) -> str:
        """``{base}/Users`` — SCIM resources live directly under the service root."""
        return f"{self._root}/Users"

    def groups_url(self) -> str:
        return f"{self._root}/Groups"


GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_DIRECTORY_BASE = "https://admin.googleapis.com/admin/directory/v1"
# Read-only directory scopes (fixed; a source cannot widen them).
GOOGLE_SCOPES = (
    "https://www.googleapis.com/auth/admin.directory.user.readonly",
    "https://www.googleapis.com/auth/admin.directory.group.readonly",
    "https://www.googleapis.com/auth/admin.directory.rolemanagement.readonly",
)
GOOGLE_SCOPE = " ".join(GOOGLE_SCOPES)


class GoogleWorkspaceConfig(ActivityFields):
    """Connector configuration for Google Workspace (Directory API, read-only).

    ``service_account_json`` is the whole key file (including ``private_key``). It is a
    write-only secret: it lives in ``DataSource.connector_secret`` and is never part of
    this config, which is why it is ``extra="forbid"`` here.
    """

    model_config = ConfigDict(extra="forbid")

    subject_email: str = Field(min_length=1, max_length=320)
    domain: str | None = Field(default=None, max_length=255)
    customer_id: str = Field(default="my_customer", max_length=64)
    include_suspended: bool = True
    include_archived: bool = False
    fetch_roles: bool = True
    page_size: int = Field(default=500, ge=1, le=1000)
    timeout_seconds: float = Field(default=20, ge=1, le=120)
    token_url: str = Field(default=GOOGLE_TOKEN_URL, max_length=512)
    directory_base: str = Field(default=GOOGLE_DIRECTORY_BASE, max_length=512)
    entitlement_prefix: str = Field(default="google:", max_length=64)

    @field_validator("subject_email")
    @classmethod
    def _subject(cls, value: str) -> str:
        text = value.strip()
        if not text or "@" not in text:
            raise ValueError("subject_email must be the admin address the key impersonates")
        return text

    @field_validator("domain", "customer_id")
    @classmethod
    def _no_whitespace(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        if any(character.isspace() for character in text):
            raise ValueError("must not contain whitespace")
        return text

    @field_validator("token_url", "directory_base")
    @classmethod
    def _http_url(cls, value: str) -> str:
        return _require_https_or_allow_private(value, "url")

    @property
    def scopes(self) -> tuple[str, ...]:
        """The fixed read-only directory scopes (never configurable)."""
        return GOOGLE_SCOPES


CONNECTOR_CONFIG_MODELS: dict[str, type[BaseModel]] = {
    "delimited_file": DelimitedFileConfig,
    "ldap": LDAPConfig,
    "entra": EntraConfig,
    "web_api": WebApiConfig,
    "scim": ScimConfig,
    "google_workspace": GoogleWorkspaceConfig,
}


def validate_connector_config(source_type: str, connector_config: dict[str, Any]) -> None:
    """Validate a connector config against its type's model (pydantic ``ValidationError``)."""
    model = CONNECTOR_CONFIG_MODELS.get(source_type)
    if model is None:
        raise ValueError(f"Unknown source type '{source_type}'")
    model.model_validate(connector_config)


class SourceBase(BaseModel):
    """Fields shared by source create and update."""

    name: str = Field(min_length=1, max_length=255)
    description: str | None = None
    source_type: str = Field(
        default="delimited_file",
        pattern=r"^(delimited_file|ldap|entra|web_api|scim|google_workspace)$",
    )
    owner_identity_id: int | None = None
    # Phase H: the technical contact responsible for access changes on this source.
    technician_identity_id: int | None = None
    is_authoritative: bool = False
    is_active: bool = True
    connector_config: dict[str, Any] = Field(default_factory=dict)
    connector_secret: str | None = Field(default=None, max_length=64 * 1024)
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
        validate_connector_config(self.source_type, self.connector_config)
        return self


class SourceCreate(SourceBase):
    """Create payload for a source."""


class SourceUpdate(BaseModel):
    """Partial update payload for a source."""

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    owner_identity_id: int | None = None
    technician_identity_id: int | None = None
    is_authoritative: bool | None = None
    is_active: bool | None = None
    connector_config: dict[str, Any] | None = None
    connector_secret: str | None = Field(default=None, max_length=64 * 1024)
    account_schema: list[SchemaAttribute] | None = None
    correlation_config: list[CorrelationCriterion] | None = None
    sync_interval_minutes: int | None = Field(default=None, ge=5, le=60 * 24 * 30)
    delete_guard_percent: int | None = Field(default=None, ge=0, le=100)
    source_type: str | None = None

    @model_validator(mode="after")
    def _validate_connector(self) -> SourceUpdate:
        if self.connector_config is not None:
            validate_connector_config(self.source_type or "delimited_file", self.connector_config)
        return self


class SourceOut(BaseModel):
    """Source representation returned by the API (secret never included)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None = None
    source_type: str
    owner_identity_id: int | None = None
    technician_identity_id: int | None = None
    technician_name: str | None = None
    technician_email: str | None = None
    owner_name: str | None = None
    owner_email: str | None = None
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


class WebApiPreviewRequest(BaseModel):
    """Pre-creation preview payload: config + optional secret, nothing is persisted."""

    connector_config: dict[str, Any] = Field(default_factory=dict)
    connector_secret: str | None = Field(default=None, max_length=4096)


class WebApiPreviewOut(BaseModel):
    """Mapped sample rows from a live Web API request (secrets are never echoed)."""

    ok: bool
    status_code: int
    latency_ms: int
    message: str
    sample_count: int
    total_seen: int
    skipped: int
    pages: int
    records: list[PreviewRecord]
    skipped_reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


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
