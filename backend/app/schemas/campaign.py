"""Pydantic contracts for certification campaigns, review items and the reviewer queue."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.catalog import CatalogLinkSummary
from app.schemas.common import NaiveUTC


class CampaignScope(BaseModel):
    """What a campaign certifies: every source, or a subset, optionally by entitlement type.

    ``identity_ids`` (Phase J) pins the review to a fixed set of identities — templates use it
    for manager-grouped campaigns; the manual campaign creator leaves it empty.
    """

    all_sources: bool = True
    source_ids: list[int] = Field(default_factory=list)
    entitlement_types: list[str] = Field(default_factory=list)
    identity_ids: list[int] = Field(default_factory=list)

    def source_id_set(self) -> set[int] | None:
        """Return the selected source ids, or None when every source is in scope."""
        if self.all_sources or not self.source_ids:
            return None
        return set(self.source_ids)


class CampaignBase(BaseModel):
    """Editable campaign fields."""

    name: str = Field(min_length=1, max_length=255)
    description: str | None = None
    reviewer_identity_id: int
    due_at: NaiveUTC | None = None
    scope: CampaignScope = Field(default_factory=CampaignScope)
    revoke_route: list[str] | None = None
    route_other_identity_id: int | None = None
    allow_self_review: bool | None = None
    reminder_policy: dict[str, Any] | None = None
    # Phase P: ordered stage kinds. Empty/omitted = the legacy single-stage flow. The order is
    # the review order (position 1-based); kinds are "manager" | "entitlement_owner" |
    # "source_owner".
    stages: list[str] = Field(default_factory=list)


class CampaignCreate(CampaignBase):
    """Create payload for a campaign."""


class CampaignUpdate(BaseModel):
    """Partial update payload (only while the campaign is still a draft)."""

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    reviewer_identity_id: int | None = None
    due_at: NaiveUTC | None = None
    scope: CampaignScope | None = None
    # Phase H: routing overrides (null = use the routing-settings default route).
    revoke_route: list[str] | None = None
    route_other_identity_id: int | None = None
    allow_self_review: bool | None = None
    reminder_policy: dict[str, Any] | None = None
    # Phase P: replace the stage list (drafts only; an empty list reverts to single-stage).
    stages: list[str] | None = None


class CampaignMetrics(BaseModel):
    """Counts and completion for one campaign."""

    total: int = 0
    pending: int = 0
    approved: int = 0
    revoked: int = 0
    completion_percent: float = 0


class CampaignOut(BaseModel):
    """Campaign representation."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None
    status: str
    scope: dict[str, Any]
    reviewer_identity_id: int | None
    reviewer_name: str | None = None
    due_at: datetime | None
    created_by: str | None
    created_at: datetime | None
    updated_at: datetime | None
    completed_at: datetime | None
    metrics: CampaignMetrics = Field(default_factory=CampaignMetrics)
    revoke_route: list[str] | None = None
    route_other_identity_id: int | None = None
    allow_self_review: bool = False
    reminder_policy: dict[str, Any] | None = None
    # Phase P: multi-stage traversal, per-stage progress and compliance sign-offs. Empty lists
    # mean the legacy single-stage flow — payloads for old campaigns gain only the empty keys.
    stages: list[CampaignStageOut] = Field(default_factory=list)
    stage_progress: list[StageProgressOut] = Field(default_factory=list)
    signoffs: list[CampaignSignoffOut] = Field(default_factory=list)


class CampaignList(BaseModel):
    """Paginated campaign list."""

    items: list[CampaignOut]
    total: int


class CampaignItemOut(BaseModel):
    """Review item with identity, entitlement and source context."""

    id: int
    campaign_id: int
    identity_id: int
    identity_name: str | None = None
    identity_username: str | None = None
    identity_email: str | None = None
    entitlement_id: int
    entitlement_name: str | None = None
    entitlement_type: str | None = None
    is_privileged: bool = False
    # Phase F: "catalog" when a linked catalog role raised the flag, else "entitlement".
    privileged_source: Literal["catalog", "entitlement"] = "entitlement"
    catalog: CatalogLinkSummary | None = None
    source_id: int | None = None
    source_name: str | None = None
    decision: str
    comment: str | None
    # Phase H: who decides, independence lock and reassignment trail.
    assignee_identity_id: int | None = None
    assignee_name: str | None = None
    self_review_locked: bool = False
    reassigned_from_identity_id: int | None = None
    reassigned_by: str | None = None
    reassigned_at: datetime | None = None
    reassignment_reason: str | None = None
    override_id: int | None = None
    decided_at: datetime | None
    decided_by: str | None
    created_at: datetime | None
    # Phase P: multi-stage position + per-stage decision history (empty for legacy campaigns).
    current_stage: int = 1
    stage_decisions: list[CampaignItemDecisionOut] = Field(default_factory=list)


class CampaignItemList(BaseModel):
    """Paginated review items."""

    items: list[CampaignItemOut]
    total: int


class DecisionIn(BaseModel):
    """Reviewer decision payload."""

    decision: Literal["approved", "revoked"]
    comment: str | None = Field(default=None, max_length=2000)


class CampaignStageOut(BaseModel):
    """One stage of a multi-stage campaign (position 1-based, kinds are fixed)."""

    position: int
    kind: str
    label: str


class StageProgressOut(BaseModel):
    """Per-stage decision counts across the campaign's items."""

    position: int
    kind: str
    label: str
    pending: int = 0
    approved: int = 0
    revoked: int = 0
    skipped: int = 0


class CampaignItemDecisionOut(BaseModel):
    """One reviewer's decision on one item at one stage (Phase P history rows)."""

    id: int
    item_id: int
    stage_position: int
    decision: str
    reviewer_identity_id: int | None = None
    reviewer_name: str | None = None
    comment: str | None = None
    decided_at: datetime | None = None
    decided_by: str | None = None


class CampaignSignoffOut(BaseModel):
    """A compliance sign-off: statement + the sha256 of the signed campaign summary."""

    id: int
    campaign_id: int
    signer_identity_id: int | None = None
    signer_name: str | None = None
    statement: str
    signed_at: datetime
    summary_sha256: str
    created_by: str | None = None


class EvidenceItemOut(BaseModel):
    """Uploaded evidence metadata (the bytes live on disk; this is the index row)."""

    id: int
    campaign_id: int
    filename: str
    mime: str
    size_bytes: int
    sha256: str
    description: str | None = None
    uploaded_by: str
    uploaded_at: datetime | None = None


class EvidenceList(BaseModel):
    """Paginated evidence list for one campaign."""

    items: list[EvidenceItemOut]
    total: int
    total_bytes: int


class EvidenceUploadOut(BaseModel):
    """An upload result: the stored row plus its audit-bound hash."""

    evidence_id: int
    campaign_id: int
    filename: str
    mime: str
    size_bytes: int
    sha256: str


class EstimateIn(BaseModel):
    """Scope preview request: what a campaign would cover, before it exists."""

    scope: CampaignScope = Field(default_factory=CampaignScope)


class EstimateOut(BaseModel):
    """Estimated review item count for a scope."""

    total: int
    identities: int
    sources: int


class GenerateOut(BaseModel):
    """Result of item generation."""

    campaign_id: int
    generated: int
    total: int
    replaced_pending: int


class ReviewQueueItem(BaseModel):
    """Pending item in the current user's review queue."""

    campaign_id: int
    campaign_name: str
    campaign_status: str
    campaign_due_at: datetime | None
    item: CampaignItemOut


class ReviewQueue(BaseModel):
    """Pending reviews for the current user, across active campaigns."""

    items: list[ReviewQueueItem]
    total: int
    campaigns: int


class ReviewQueueCounts(BaseModel):
    """Badge counts for the current user."""

    pending: int
    campaigns: int
    due_soon: int
