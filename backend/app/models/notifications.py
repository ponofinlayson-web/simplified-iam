"""Notification policies, their reminder state per reference/recipient, templates and the bell.

``NotificationPolicy`` is one row per event (seeded by the migration) and is what the
administrator edits: who is told, how often, how many times and whether administrators are
escalated. ``ReminderState`` is the runtime bookkeeping — one row per
(event, reference, recipient) with the occurrence counter and the next due time. ``Notification``
is the in-app row behind the bell; recipients without a login only get mail.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.mixins import TimestampMixin, utcnow

REPEAT_UNITS = ("minutes", "hours", "days", "weeks", "months")

# Scoped override scope kinds (Phase K): most-specific-wins over a policy/template.
SCOPE_KINDS = ("all", "source", "access_profile", "privileged_only")

# Roles an extra recipient of a scoped rule may name (the same vocabulary as routing).
EXTRA_RECIPIENT_ROLES = ("manager", "source_owner", "technician", "administrator", "other")

# (event_key, enabled, repeat_every, repeat_unit, max_repeats, escalate_after_repeats, subject,
#  intro_text) — the seeded defaults. ``None`` means "until acted upon" / "never escalate".
# ``reassignment`` is a one-shot: no repeat, no escalation.
POLICY_DEFAULTS: tuple[tuple[Any, ...], ...] = (
    (
        "certification_review_pending",
        True,
        7,
        "days",
        None,
        None,
        "Action needed: {campaign_name} is waiting for your decision",
        "Hello {recipient_name}, {pending_count} item(s) in {campaign_name} are waiting for a "
        "decision. Due {due_date}.",
    ),
    (
        "certification_overdue",
        True,
        1,
        "days",
        None,
        1,
        "Overdue: {campaign_name} still needs a decision",
        "Hello {recipient_name}, {campaign_name} was due {due_date} and still has "
        "{pending_count} item(s) pending.",
    ),
    (
        "remediation_open",
        True,
        3,
        "days",
        None,
        3,
        "Action needed: remove {item_name} from {identity_name}",
        "Hello {recipient_name}, a certification decision revoked {item_name} for "
        "{identity_name} on {source_name}. Remove the access and mark the task done.",
    ),
    (
        "reassignment",
        True,
        1,
        "days",
        1,
        None,
        "Review reassigned to you: {campaign_name}",
        "Hello {recipient_name}, a review item about {identity_name} ({item_name}) in "
        "{campaign_name} was reassigned to you.",
    ),
    (
        "remediation_detected",
        True,
        1,
        "days",
        1,
        None,
        "Verified: {item_name} was removed from {identity_name}",
        "Hello {recipient_name}, the last sync of {source_name} no longer holds {item_name} for "
        "{identity_name}. The remediation task was closed automatically.",
    ),
    (
        "remediation_still_present",
        True,
        1,
        "days",
        1,
        None,
        "Still present: {item_name} for {identity_name}",
        "Hello {recipient_name}, {item_name} is still held by {identity_name} on {source_name} "
        "after the task was marked done. Please check the account and remove the access.",
    ),
    (
        "self_approval_override_pending",
        True,
        2,
        "days",
        10,
        3,
        "Approval needed: a self-review override is waiting",
        "Hello {recipient_name}, a request to allow a self-review decision is waiting for an "
        "administrator's approval.",
    ),
    (
        "access_request_approval_pending",
        True,
        2,
        "days",
        10,
        3,
        "Approval needed: an access request is waiting",
        "Hello {recipient_name}, an access request for {identity_name} is waiting for your "
        "decision.",
    ),
    (
        "access_request_fulfilment_pending",
        True,
        2,
        "days",
        10,
        3,
        "Fulfilment pending: an approved access request",
        "Hello {recipient_name}, an access request for {identity_name} was approved and is "
        "waiting to be fulfilled.",
    ),
    (
        "lifecycle_event",
        True,
        1,
        "days",
        1,
        None,
        "Identity event: {event_type} for {identity_name}",
        "Hello {recipient_name}, {identity_name} ({username}) had a {event_type} event on "
        "{source_name}.",
    ),
    (
        "request_activated",
        True,
        1,
        "days",
        1,
        None,
        "Active now: {item_name} for {identity_name}",
        "Hello {recipient_name}, access to {item_name} for {identity_name} is now active "
        "(starts {starts_at}).",
    ),
    (
        "request_expired",
        True,
        1,
        "days",
        1,
        None,
        "Expired: {item_name} for {identity_name}",
        "Hello {recipient_name}, the access window for {item_name} for {identity_name} ended "
        "on {expires_at}; revocation is open.",
    ),
    (
        # Phase P: one-off — a multi-stage campaign reached the recipient's stage for an item.
        "campaign_stage_ready",
        True,
        1,
        "days",
        1,
        None,
        "Your review stage is ready: {campaign_name} ({stage_name})",
        "Hello {recipient_name}, {campaign_name} reached your {stage_name} review stage for "
        "{identity_name} ({item_name}). Due {due_date}.",
    ),
)


def default_subject(event_key: str) -> str:
    """The seeded subject for an event (also the template default)."""
    for row in POLICY_DEFAULTS:
        if row[0] == event_key:
            return str(row[6])
    raise KeyError(event_key)


def default_intro(event_key: str) -> str:
    """The seeded intro text for an event (also the template default)."""
    for row in POLICY_DEFAULTS:
        if row[0] == event_key:
            return str(row[7])
    raise KeyError(event_key)


def default_policy(event_key: str) -> dict[str, Any]:
    """The full seeded policy row for an event."""
    for key, enabled, every, unit, max_repeats, escalate, subject, intro in POLICY_DEFAULTS:
        if key == event_key:
            return {
                "event_key": key,
                "enabled": enabled,
                "repeat_every": every,
                "repeat_unit": unit,
                "max_repeats": max_repeats,
                "escalate_after_repeats": escalate,
                "subject": subject,
                "intro_text": intro,
                "digest": False,
                "repeat_while_pending_gt": 0,
            }
    raise KeyError(event_key)


class NotificationPolicy(Base, TimestampMixin):
    """Who/what/when/why for one event, editable in Settings → Notifications."""

    __tablename__ = "notification_policies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    repeat_every: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    repeat_unit: Mapped[str] = mapped_column(String(16), default="days", nullable=False)
    max_repeats: Mapped[int | None] = mapped_column(Integer, nullable=True)
    escalate_after_repeats: Mapped[int | None] = mapped_column(Integer, nullable=True)
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    intro_text: Mapped[str] = mapped_column(Text, nullable=False)
    # Phase K: digest one mail per recipient per interval instead of one per item.
    digest: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Phase K: stop repeating a reference once its pending count is <= N (0 = today's behaviour).
    repeat_while_pending_gt: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class NotificationRule(Base, TimestampMixin):
    """A scoped override: event + scope (all | source | access profile | privileged-only) +
    extra recipients + an optional subject/intro override. Most-specific scope wins."""

    __tablename__ = "notification_rules"
    __table_args__ = (Index("ix_notification_rules_event_scope", "event_key", "scope_kind"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    event_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    scope_kind: Mapped[str] = mapped_column(String(32), nullable=False, default="all")
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=True
    )
    access_profile_id: Mapped[int | None] = mapped_column(
        ForeignKey("access_profiles.id", ondelete="CASCADE"), nullable=True
    )
    extra_recipients: Mapped[list[Any]] = mapped_column(JSON, default=list, nullable=False)
    subject: Mapped[str | None] = mapped_column(String(255), nullable=True)
    intro_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class NotificationTemplate(Base, TimestampMixin):
    """Editable subject/intro per event (kept separate from the schedule so resets are clear)."""

    __tablename__ = "notification_templates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    intro_text: Mapped[str] = mapped_column(Text, nullable=False)


class ReminderState(Base, TimestampMixin):
    """Occurrence counter and schedule for one (event, reference, recipient)."""

    __tablename__ = "reminder_states"
    __table_args__ = (
        UniqueConstraint(
            "event_key",
            "reference_type",
            "reference_id",
            "recipient_user_id",
            name="uq_reminder_state_recipient",
        ),
        Index("ix_reminder_states_open_next_due", "closed_at", "next_due_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_key: Mapped[str] = mapped_column(String(64), nullable=False)
    reference_type: Mapped[str] = mapped_column(String(32), nullable=False)
    reference_id: Mapped[int] = mapped_column(Integer, nullable=False)
    recipient_user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    first_sent_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    last_sent_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    occurrence: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    next_due_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    escalated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    meta: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class Notification(Base):
    """One in-app notification (the bell). Only created for recipients who have a login."""

    __tablename__ = "notifications"
    __table_args__ = (Index("ix_notifications_user_read", "user_id", "read_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[str] = mapped_column(Text, default="", nullable=False)
    reference_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reference_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    link: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
