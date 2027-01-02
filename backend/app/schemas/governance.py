"""Phase H schemas: precedence, routing, independence, remediation, notification policies."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.notifications import POLICY_DEFAULTS
from app.models.routing import ROUTE_ROLES

RoleName = Literal["manager", "source_owner", "technician", "administrator", "other"]

KNOWN_EVENT_KEYS = frozenset(row[0] for row in POLICY_DEFAULTS)
RepeatUnit = Literal["minutes", "hours", "days", "weeks", "months"]

EVENT_KEYS = (
    "certification_review_pending",
    "certification_overdue",
    "remediation_open",
    "reassignment",
    "self_approval_override_pending",
    "access_request_approval_pending",
    "access_request_fulfilment_pending",
)


# ------------------------------------------------------------------------------------------
# Identity precedence
# -----------------------------------------------------------------------------------------


class PrecedenceSource(BaseModel):
    """One source in the precedence list (authoritative ones are ordered)."""

    id: int
    name: str
    source_type: str
    rank: int
    account_count: int
    identities: int
    has_profile: bool
    profile_name: str | None = None


class PrecedenceOut(BaseModel):
    order: list[PrecedenceSource]
    source_ids: list[int]
    authoritative_missing_profile: list[PrecedenceSource] = Field(default_factory=list)
    non_authoritative: list[PrecedenceSource] = Field(default_factory=list)
    updated_by: str | None = None
    updated_at: datetime | None = None
    total_identities: int
    unclaimed_identities: int


class PrecedenceUpdate(BaseModel):
    """Ordered authoritative source ids (every authoritative source appears exactly once)."""

    source_ids: list[int] = Field(min_length=1)
    confirm: bool = False


class PrecedenceImpactSample(BaseModel):
    identity_id: int
    username: str
    display_name: str | None = None
    from_source_id: int | None = None
    to_source_id: int | None = None
    manager: dict[str, Any] | None = None
    fields: list[str] | None = None


class PrecedenceImpact(BaseModel):
    order: list[int]
    source_ids: list[int]
    attribute_source_changed: int
    manager_changed: int
    value_changes: int
    identities_affected: int
    unchanged: bool
    sample: list[PrecedenceImpactSample]


class PrecedenceRecomputeOut(BaseModel):
    identities: int
    attribute_source_changed: int
    manager_changed: int
    value_changes: int
    changes: list[dict[str, Any]] = Field(default_factory=list)


class PrecedenceApplied(PrecedenceOut):
    """The saved precedence plus the recompute result from the apply request."""

    recompute: PrecedenceRecomputeOut


# ------------------------------------------------------------------------------------------
# Routing
# -----------------------------------------------------------------------------------------


class RoutingSettingsIn(BaseModel):
    default_revoke_route: list[str] = Field(default_factory=list)
    default_approval_route: list[str] = Field(default_factory=list)
    default_fulfilment_route: list[str] = Field(default_factory=list)
    default_technician_identity_id: int | None = None
    fallback_to_admins: bool = True
    allow_self_review: bool = False
    allow_on_behalf: bool = True
    require_justification: bool = False
    max_open_per_identity: int = Field(default=5, ge=1, le=100)

    @field_validator("default_revoke_route", "default_approval_route", "default_fulfilment_route")
    @classmethod
    def _known_roles(cls, value: list[str]) -> list[str]:
        for role in value:
            if role not in ROUTE_ROLES:
                raise ValueError(f"Unknown route role: {role}")
        return value


class RoutingSettingsOut(BaseModel):
    default_revoke_route: list[str]
    default_approval_route: list[str]
    default_fulfilment_route: list[str]
    default_technician_identity_id: int | None
    default_technician_name: str | None = None
    fallback_to_admins: bool
    allow_self_review: bool
    allow_on_behalf: bool
    require_justification: bool
    max_open_per_identity: int
    updated_by: str | None = None
    updated_at: datetime | None = None


class RoutePreviewIn(BaseModel):
    """Dry-run of a route for a given identity/source, used by the Settings live preview."""

    route: list[str] = Field(min_length=1)
    identity_id: int
    source_id: int | None = None
    exclude_identity_id: int | None = None
    other_identity_id: int | None = None
    fallback_to_admins: bool | None = None
    default_technician_identity_id: int | None = None


class RoutePreviewOut(BaseModel):
    role: str | None
    identity_id: int | None
    identity_name: str | None = None
    is_admin_fallback: bool
    roles_tried: list[str]
    skipped: list[dict[str, str]]


# ------------------------------------------------------------------------------------------
# Independence / overrides
# -----------------------------------------------------------------------------------------


class ReassignIn(BaseModel):
    item_ids: list[int] = Field(min_length=1)
    target_role: Literal["manager", "source_owner", "technician", "other"]
    target_identity_id: int | None = None
    reason: str = Field(min_length=1)


class OverrideRequestIn(BaseModel):
    reason: str = Field(min_length=1)
    reference_type: Literal["campaign_item", "access_request_approval"] = "campaign_item"
    reference_id: int
    requested_for_identity_id: int | None = None


class OverrideDecideIn(BaseModel):
    approve: bool
    note: str | None = None


class OverrideOut(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: int
    reference_type: str
    reference_id: int
    campaign_id: int | None = None
    access_request_id: int | None = None
    requested_for_identity_id: int | None
    requested_for_name: str | None = None
    reason: str
    status: str
    requested_by: str
    decided_by: str | None = None
    decided_at: datetime | None = None
    decision_note: str | None = None
    created_at: datetime


class OverrideList(BaseModel):
    items: list[OverrideOut]
    total: int


# ------------------------------------------------------------------------------------------
# Remediation
# -----------------------------------------------------------------------------------------


class TaskNoteIn(BaseModel):
    note: str = Field(min_length=1)


class TaskReassignIn(BaseModel):
    target_role: Literal["manager", "source_owner", "technician", "other"]
    target_identity_id: int | None = None
    reason: str = Field(min_length=1)


class TaskList(BaseModel):
    items: list[dict[str, Any]]
    total: int
    counts: dict[str, int]


class TaskOut(BaseModel):
    id: int
    kind: str
    status: str
    verification: str
    campaign_id: int | None
    campaign_name: str | None
    campaign_item_id: int | None
    identity_id: int
    identity_name: str | None
    identity_username: str | None
    identity_email: str | None
    entitlement_id: int
    entitlement_name: str | None
    entitlement_type: str | None
    source_id: int | None
    source_name: str | None
    assignee_identity_id: int | None
    assignee_name: str | None
    route_used: dict[str, Any]
    decided_by: str | None
    decided_at: datetime | None
    decided_comment: str | None
    done_by: str | None
    done_at: datetime | None
    done_note: str | None
    detected_at: datetime | None
    cancelled_by: str | None
    cancelled_at: datetime | None
    cancel_note: str | None
    last_verified_at: datetime | None
    created_at: datetime
    accounts: list[dict[str, Any]] = Field(default_factory=list)
    # Phase H run 2: grant tasks belong to an access request.
    access_request_id: int | None = None
    entitlements: list[dict[str, Any]] = Field(default_factory=list)
    # Phase Q: outbound ITSM sync (ServiceNow / Jira), null until pushed.
    external_system: str | None = None
    external_ref: str | None = None
    external_status: str | None = None
    external_url: str | None = None
    external_synced_at: datetime | None = None


# ------------------------------------------------------------------------------------------
# Notification policies
# -----------------------------------------------------------------------------------------


class PolicyIn(BaseModel):
    enabled: bool = True
    repeat_every: int = Field(ge=1, le=365)
    repeat_unit: RepeatUnit
    max_repeats: int | None = Field(default=None, ge=1, le=365)
    escalate_after_repeats: int | None = Field(default=None, ge=1, le=365)
    digest: bool = False
    repeat_while_pending_gt: int = Field(default=0, ge=0, le=100000)
    subject: str = Field(min_length=1, max_length=255)
    intro_text: str = Field(min_length=1)

    @field_validator("subject")
    @classmethod
    def _no_line_breaks(cls, value: str) -> str:
        if "\r" in value or "\n" in value:
            raise ValueError("The subject must not contain line breaks")
        return value


class PolicyOut(BaseModel):
    event_key: str
    label: str
    enabled: bool
    repeat_every: int
    repeat_unit: RepeatUnit
    repeat_label: str
    max_repeats: int | None
    max_label: str
    escalate_after_repeats: int | None
    escalate_label: str
    digest: bool
    repeat_while_pending_gt: int
    repeat_while_label: str
    subject: str
    intro_text: str
    default_subject: str
    default_intro_text: str


class TemplateIn(BaseModel):
    subject: str = Field(min_length=1, max_length=255)
    intro_text: str = Field(min_length=1)

    @field_validator("subject")
    @classmethod
    def _no_line_breaks(cls, value: str) -> str:
        if "\r" in value or "\n" in value:
            raise ValueError("The subject must not contain line breaks")
        return value


class TemplateOut(BaseModel):
    event_key: str
    label: str
    subject: str
    intro_text: str


class PlaceholderOut(BaseModel):
    name: str
    help: str


# ------------------------------------------------------------------------------------------
# Notification rules (scoped overrides)
# ------------------------------------------------------------------------------------------


class ExtraRecipientIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["role", "identity"]
    role: RoleName | None = None
    identity_id: int | None = None


class RuleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=255)
    event_key: str = Field(min_length=1, max_length=64)
    scope_kind: Literal["all", "source", "access_profile", "privileged_only"] = "all"
    source_id: int | None = None
    access_profile_id: int | None = None
    extra_recipients: list[ExtraRecipientIn] = Field(default_factory=list)
    subject: str | None = Field(default=None, max_length=255)
    intro_text: str | None = None
    enabled: bool = True

    @field_validator("event_key")
    @classmethod
    def _known_event(cls, value: str) -> str:
        if value not in KNOWN_EVENT_KEYS:
            raise ValueError("Unknown notification event")
        return value

    @field_validator("subject")
    @classmethod
    def _no_line_breaks(cls, value: str | None) -> str | None:
        if value is not None and ("\r" in value or "\n" in value):
            raise ValueError("The subject must not contain line breaks")
        return value

    @model_validator(mode="after")
    def _scope_and_recipients_consistent(self) -> RuleIn:
        if self.scope_kind == "source" and self.source_id is None:
            raise ValueError("source_id is required for a source-scoped rule")
        if self.scope_kind == "access_profile" and self.access_profile_id is None:
            raise ValueError("access_profile_id is required for an access-profile-scoped rule")
        if self.scope_kind in ("all", "privileged_only") and (
            self.source_id is not None or self.access_profile_id is not None
        ):
            raise ValueError("source_id / access_profile_id are not allowed for this scope")
        for entry in self.extra_recipients:
            if entry.type == "role":
                if entry.role is None:
                    raise ValueError("role is required for a role recipient")
                if entry.role == "other" and entry.identity_id is None:
                    raise ValueError("role 'other' needs identity_id")
            elif entry.type == "identity" and entry.identity_id is None:
                raise ValueError("identity_id is required for an identity recipient")
        return self


class RuleOut(BaseModel):
    id: int
    name: str | None
    event_key: str
    scope_kind: str
    source_id: int | None
    access_profile_id: int | None
    extra_recipients: list[ExtraRecipientIn]
    subject: str | None
    intro_text: str | None
    enabled: bool


class RuleList(BaseModel):
    items: list[RuleOut]
    total: int


class NotificationItem(BaseModel):
    id: int
    kind: str
    title: str
    body: str
    reference_type: str | None
    reference_id: str | None
    link: str | None
    created_at: str | None
    read_at: str | None


class NotificationInbox(BaseModel):
    items: list[NotificationItem]
    total: int
    unread: int


class MarkReadIn(BaseModel):
    """Mark all (no ids) or the listed notifications as read."""

    ids: list[int] | None = None


class UnreadCount(BaseModel):
    unread: int
