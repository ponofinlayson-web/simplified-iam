"""Phase H run 2: access requests, approvals, comments, routing preview and stats."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

RequestStatus = Literal[
    "pending_override",
    "pending",
    "approved",
    "rejected",
    "cancelled",
    "fulfilled",
    "scheduled",
    "expired",
]
ApprovalStatus = Literal["locked", "pending", "approved", "rejected", "skipped"]


class RequestCreateIn(BaseModel):
    """Submit a request for an access profile (for oneself, or for a report / anybody as admin)."""

    access_profile_id: int
    identity_id: int | None = None
    justification: str | None = Field(default=None, max_length=4000)
    comment: str | None = Field(default=None, max_length=4000)
    # Phase N: the optional access window.
    starts_at: datetime | None = None
    expires_at: datetime | None = None


class RequestDecideIn(BaseModel):
    """One approver decides their row; a rejection needs a comment.

    ``approval_id`` belongs in the path (``/approvals/{approval_id}/decide``); the older flat
    route ``/decide`` takes it in the body.
    """

    approval_id: int | None = None
    decision: Literal["approved", "rejected"]
    comment: str | None = Field(default=None, max_length=4000)


class RequestReassignIn(BaseModel):
    """Move an approval row to manager / source owner / technician / other.

    ``approval_id`` belongs in the path (``/approvals/{approval_id}/reassign``); the older flat
    route ``/reassign`` takes it in the body.
    """

    approval_id: int | None = None
    target_role: Literal["manager", "source_owner", "technician", "other"]
    target_identity_id: int | None = None
    reason: str = Field(min_length=1, max_length=4000)


class RequestCancelIn(BaseModel):
    comment: str | None = Field(default=None, max_length=4000)


class RequestCommentIn(BaseModel):
    body: str = Field(min_length=1, max_length=4000)


class RequestIdentityRef(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    display_name: str | None = None
    email: str | None = None


class RequestEntitlementRef(BaseModel):
    id: int
    name: str
    display_name: str | None = None
    is_privileged: bool = False
    entitlement_type: str | None = None
    catalog: dict[str, Any] | None = None


class RequestProfileRef(BaseModel):
    id: int
    name: str
    description: str | None = None
    source_id: int
    is_active: bool = True
    requestable: bool = True
    approval_route: list[str] | None = None
    route_other_identity_id: int | None = None
    entitlements: list[RequestEntitlementRef] = Field(default_factory=list)


class RequestApprovalOut(BaseModel):
    id: int
    role: str
    assignee_identity_id: int | None = None
    assignee_name: str | None = None
    assignee_email: str | None = None
    delegated_from_identity_id: int | None = None
    delegated_from_name: str | None = None
    status: ApprovalStatus
    skip_reason: str | None = None
    comment: str | None = None
    decided_at: datetime | None = None
    decided_by: str | None = None
    override_id: int | None = None
    reassigned: bool = False
    reassigned_from_identity_id: int | None = None
    reassigned_by: str | None = None
    reassigned_at: datetime | None = None
    reassignment_reason: str | None = None


class RequestCommentOut(BaseModel):
    id: int
    author: str
    author_user_id: int | None = None
    body: str
    created_at: datetime


class RequestTimelineEvent(BaseModel):
    at: datetime | None
    event: str
    by: str | None = None


class RequestListRow(BaseModel):
    """One row of the lists (cards, table): enough to act without the detail payload."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    status: RequestStatus
    identity_id: int
    identity_username: str | None = None
    identity_name: str | None = None
    identity_email: str | None = None
    requested_by_user_id: int
    requested_by: str | None = None
    on_behalf: bool = False
    access_profile_id: int
    profile_name: str | None = None
    source_id: int
    source_name: str | None = None
    justification: str | None = None
    starts_at: datetime | None = None
    expires_at: datetime | None = None
    approved_at: datetime | None = None
    decided_at: datetime | None = None
    closed_at: datetime | None = None
    created_at: datetime | None = None
    fulfilment_task_id: int | None = None
    needs_override: bool = False
    pending_approvals: int = 0
    # The caller's own row (if any) so a card can show Approve/Reject without a second call.
    my_approval_id: int | None = None
    my_approval_status: str | None = None
    my_role: str | None = None


class RequestList(BaseModel):
    items: list[RequestListRow]
    total: int


class RequestStats(BaseModel):
    open: int
    pending_override: int
    awaiting_fulfilment: int
    fulfilled_30d: int
    rejected_30d: int
    scheduled: int = 0
    expiring_30d: int = 0


class RouteStepOut(BaseModel):
    role: str
    assignee_identity_id: int | None = None
    assignee_name: str | None = None
    delegated_from_identity_id: int | None = None
    delegated_from_name: str | None = None
    locked: bool = False
    lock_reason: str | None = None


class RequestRoutingOut(BaseModel):
    """The "who approves" preview: every role, with locked rows flagged."""

    access_profile_id: int
    identity_id: int
    roles: list[str]
    steps: list[RouteStepOut]
    skipped: list[dict[str, str]]
    admin_fallback: bool = False
    needs_override: bool = False
    sentence: str


class RequestDetailOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    status: RequestStatus
    identity_id: int
    identity: RequestIdentityRef | None = None
    requested_by_user_id: int
    requested_by: str | None = None
    requested_by_identity_id: int | None = None
    on_behalf: bool = False
    access_profile_id: int
    access_profile: RequestProfileRef | None = None
    source_id: int
    source_name: str | None = None
    justification: str | None = None
    starts_at: datetime | None = None
    expires_at: datetime | None = None
    approved_at: datetime | None = None
    decided_at: datetime | None = None
    closed_at: datetime | None = None
    created_at: datetime | None = None
    fulfilment_task_id: int | None = None
    fulfilment_task: dict[str, Any] | None = None
    fulfilment_checklist: list[dict[str, Any]] = Field(default_factory=list)
    cancelled_by_user_id: int | None = None
    # Phase I: the SoD conflicts a ``warn`` policy let through at submit time.
    policy_flags: list[dict[str, Any]] | None = None
    approvals: list[RequestApprovalOut] = Field(default_factory=list)
    overrides: list[dict[str, Any]] = Field(default_factory=list)
    comments: list[RequestCommentOut] = Field(default_factory=list)
    timeline: list[RequestTimelineEvent] = Field(default_factory=list)


class PendingApprovalOut(BaseModel):
    """One card in the approvals work queue: the row plus enough of the request to act."""

    approval_id: int
    role: str
    status: ApprovalStatus
    locked: bool = False
    # Why the row is locked (self-approval) — shown on the card instead of the buttons.
    lock_reason: str | None = None
    request_id: int
    request_status: RequestStatus
    identity_id: int
    identity_name: str | None = None
    identity_email: str | None = None
    requested_by: str | None = None
    on_behalf: bool = False
    profile_id: int
    profile_name: str | None = None
    source_id: int
    source_name: str | None = None
    justification: str | None = None
    created_at: datetime | None = None
    # Phase I: SoD conflicts a ``warn`` policy let through at submit (approver banner).
    policy_flags: list[dict[str, Any]] | None = None
    entitlements: list[RequestEntitlementRef] = Field(default_factory=list)


class PendingApprovals(BaseModel):
    items: list[PendingApprovalOut]
    total: int


class BulkRequestItemIn(BaseModel):
    """One item of a bulk submit: a full single request except for the shared comment."""

    access_profile_id: int
    identity_id: int | None = None
    justification: str | None = Field(default=None, max_length=4000)
    comment: str | None = Field(default=None, max_length=4000)
    starts_at: datetime | None = None
    expires_at: datetime | None = None


class BulkRequestIn(BaseModel):
    """Submit many requests at once; ``comment`` applies to every item without one."""

    items: list[BulkRequestItemIn] = Field(min_length=1, max_length=200)
    comment: str | None = Field(default=None, max_length=4000)


class BulkCreatedOut(BaseModel):
    id: int
    access_profile_id: int
    identity_id: int
    status: RequestStatus
    starts_at: datetime | None = None
    expires_at: datetime | None = None


class BulkFailedOut(BaseModel):
    index: int
    code: str | None = None
    detail: str


class BulkRequestOut(BaseModel):
    created: list[BulkCreatedOut]
    failed: list[BulkFailedOut]


class RequestAck(BaseModel):
    ok: bool = True
    id: int
    status: RequestStatus


# ---- Phase I: separation-of-duties conflict preview -------------------------------------------


class PolicyConflictRef(BaseModel):
    """One policy a grant would conflict with (the 409 ``violations`` item / ``policy_flags``)."""

    policy_id: int
    policy_name: str
    severity: str
    enforcement: str
    evidence: dict[str, Any]


class PolicyCheckIn(BaseModel):
    """What-if: the conflicts a grant would cause before it is submitted."""

    access_profile_id: int | None = None
    identity_id: int | None = None
    entitlement_ids: list[int] | None = None


class PolicyCheckOut(BaseModel):
    """``blocked`` when a ``block`` policy conflicts; ``violations`` lists every conflict."""

    blocked: bool = False
    violations: list[PolicyConflictRef] = Field(default_factory=list)
    warnings: list[PolicyConflictRef] = Field(default_factory=list)
