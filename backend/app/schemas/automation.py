"""Automation rule schemas (Phase L): bounded rules + dry-run + evaluate.

The enums are ``Literal`` so a bad value is a 422 at the boundary; the condition/action value
shapes and reference existence are validated in ``app.services.automation`` (shared with the
dry-run path). Payload key sets are pinned by a contract test.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

EventType = Literal["joiner", "mover", "leaver", "access_granted", "access_removed"]
Condition = Literal[
    "always", "source", "department", "account_type", "privileged", "lifecycle_state"
]
Action = Literal["notify", "create_remediation", "create_access_request", "mark"]


class AutomationRuleIn(BaseModel):
    """Create/update payload for one bounded rule."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=255)
    event_type: EventType
    condition: Condition
    condition_value: dict[str, Any] | None = None
    action: Action
    action_config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class AutomationRuleOut(BaseModel):
    id: int
    name: str | None
    event_type: str
    condition: str
    condition_value: dict[str, Any] | None
    action: str
    action_config: dict[str, Any]
    enabled: bool


class AutomationRuleList(BaseModel):
    items: list[AutomationRuleOut]
    total: int


class DryRunIn(BaseModel):
    """A dry-run request: either ``rule_id`` (a saved rule) or the draft rule fields."""

    model_config = ConfigDict(extra="forbid")

    rule_id: int | None = None
    name: str | None = None
    event_type: EventType | None = None
    condition: Condition | None = None
    condition_value: dict[str, Any] | None = None
    action: Action | None = None
    action_config: dict[str, Any] | None = None
    enabled: bool | None = None
    limit: int = Field(default=100, ge=1, le=1000)
    from_occurred: datetime | None = None
    to_occurred: datetime | None = None


class DryRunMatch(BaseModel):
    event_id: int
    event_type: str
    identity_id: int
    occurred_at: str | None
    would_fire: str


class DryRunOut(BaseModel):
    scanned: int
    matches: int
    would_fire: list[DryRunMatch]
