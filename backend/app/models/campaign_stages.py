"""Phase P: campaign stages, per-stage decisions, compliance sign-offs and evidence items."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base
from app.models.mixins import TimestampMixin

STAGE_KINDS = ("manager", "entitlement_owner", "source_owner")
STAGE_DECISIONS = ("pending", "approved", "revoked", "skipped")


class CampaignStage(Base, TimestampMixin):
    """One review stage of a multi-stage campaign (position 1 = first reviewers).

    A campaign with stage rows is multi-stage; an empty set means the legacy single-stage flow,
    which behaves exactly as it did before this table existed.
    """

    __tablename__ = "campaign_stages"
    __table_args__ = (
        UniqueConstraint("campaign_id", "position", name="uq_campaign_stage_position"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False, index=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)

    campaign: Mapped[Campaign] = relationship(  # noqa: F821
        back_populates="stages", viewonly=True
    )

    def reviewer_label(self) -> str:
        return self.kind.replace("_", " ")


class CampaignItemDecision(Base, TimestampMixin):
    """One reviewer's decision on one item at one stage (rows, so history is preserved)."""

    __tablename__ = "campaign_item_decisions"
    __table_args__ = (
        UniqueConstraint("item_id", "stage_position", name="uq_campaign_item_decision"),
        Index("ix_campaign_item_decisions_item", "item_id", "stage_position"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    item_id: Mapped[int] = mapped_column(
        ForeignKey("campaign_items.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stage_position: Mapped[int] = mapped_column(Integer, nullable=False)
    decision: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    reviewer_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"), nullable=True, index=True
    )
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(255), nullable=True)

    reviewer: Mapped[Identity | None] = relationship(  # noqa: F821
        foreign_keys=[reviewer_identity_id], viewonly=True
    )


class CampaignSignoff(Base, TimestampMixin):
    """A compliance sign-off on a completed (or completable) campaign; several may exist."""

    __tablename__ = "campaign_signoffs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False, index=True
    )
    signer_identity_id: Mapped[int | None] = mapped_column(
        ForeignKey("identities.id", ondelete="SET NULL"), nullable=True, index=True
    )
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    signed_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    summary_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(255), nullable=True)

    signer: Mapped[Identity | None] = relationship(  # noqa: F821
        foreign_keys=[signer_identity_id], viewonly=True
    )
    campaign: Mapped[Campaign] = relationship(  # noqa: F821
        back_populates="signoffs", viewonly=True
    )


class EvidenceItem(Base, TimestampMixin):
    """An uploaded evidence artefact: bytes on disk under the media dir, metadata + hash here.

    The sha256 is carried into the ``evidence.uploaded`` audit entry — the hash **is** the
    audit-chain binding between the file and the certification record.
    """

    __tablename__ = "evidence_items"
    __table_args__ = (Index("ix_evidence_items_sha256", "sha256"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False, index=True
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_path: Mapped[str] = mapped_column(String(512), nullable=False)
    mime: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    uploaded_by: Mapped[str] = mapped_column(String(255), nullable=False)

    campaign: Mapped[Campaign] = relationship(  # noqa: F821
        back_populates="evidence", viewonly=True
    )
