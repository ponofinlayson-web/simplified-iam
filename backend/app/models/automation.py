"""Bounded automation rules (Phase L): fixed enums, no scripting.

A rule says "when this lifecycle event happens and this condition matches, do this action".
Everything a rule can say is an enum pick plus a value chosen from a fixed, validated set —
there is no expression language and no user-supplied code anywhere.

``AutomationRun`` is the single-owner ledger: one row per fired event (``event_id`` unique),
which is what makes a re-sweep of the scheduler job safe — a second process or a re-run is a
no-op through the unique-key savepoint-collision pattern.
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

# Fixed event vocabulary (also the ``lifecycle_events.event_type`` domain).
AUTOMATION_EVENT_TYPES = ("joiner", "mover", "leaver", "access_granted", "access_removed")

# Fixed condition list (no expressions).
AUTOMATION_CONDITIONS = (
    "always",
    "source",
    "department",
    "account_type",
    "privileged",
    "lifecycle_state",
)

# Fixed action list (no scripting).
AUTOMATION_ACTIONS = ("notify", "task", "access_request", "mark")

# ``task`` kinds (mirrors RemediationTask.TASK_KINDS, plus ``review``).
AUTOMATION_TASK_KINDS = ("remove", "grant", "review")

# ``notify`` recipient roles: the K routing roles plus ``reviewer`` (the certification reviewer)
# and ``identity`` (the event's person). Unresolvable roles fall back to the administrators.
NOTIFY_ROLES = (
    "manager",
    "source_owner",
    "technician",
    "reviewer",
    "administrator",
    "identity",
)

# ``mark`` targets and the allowed values they may take (enum-bounded).
MARK_TARGETS = ("lifecycle_state", "is_active")

# Seeded defaults (condition ``always``, enabled, lowest ids): joiner/mover open a review task for
# the reviewer, leaver opens a remove task for the remediator. Seeded only when the table is empty.
DEFAULT_AUTOMATION_RULES = (
    ("joiner", "task", {"task_kind": "review"}),
    ("mover", "task", {"task_kind": "review"}),
    ("leaver", "task", {"task_kind": "remove"}),
)

# Condition-value shapes:
#   always           -> null
#   source           -> {"source_id": int}
#   department       -> {"departments": [str]}
#   account_type     -> {"account_type": "person" | "service"}
#   privileged       -> {"privileged": bool}
#   lifecycle_state  -> {"states": [str]}   (values from Identity.LIFECYCLE_STATES)
#
# Action-config shapes:
#   notify         -> {"template_event_key": str, "recipients": [{"type": "role"|"identity",
#                      "role"?, "identity_id"?}]}  (template default "lifecycle_event")
#   task           -> {"task_kind": "remove" | "grant" | "review"}  (default by event type)
#   access_request -> {"access_profile_id": int}
#   mark           -> {"target": "lifecycle_state" | "is_active", "value": ...}


class AutomationRule(Base, TimestampMixin):
    """One bounded rule: event type + condition + action."""

    __tablename__ = "automation_rules"
    __table_args__ = (Index("ix_automation_rules_event_enabled", "event_type", "enabled"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    condition: Mapped[str] = mapped_column(String(32), nullable=False)
    condition_value: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    action_config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class AutomationRun(Base, TimestampMixin):
    """The fire-once ledger: one row per event, recording what the winning rule did."""

    __tablename__ = "automation_runs"
    __table_args__ = (UniqueConstraint("event_id", name="uq_automation_runs_event_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[int] = mapped_column(
        ForeignKey("lifecycle_events.id", ondelete="CASCADE"), nullable=False, index=True
    )
    rule_id: Mapped[int | None] = mapped_column(
        ForeignKey("automation_rules.id", ondelete="SET NULL"), nullable=True
    )
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    result: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    fired_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="success", nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
