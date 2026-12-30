"""Automation rules (Phase L): list, create, update, delete, dry-run, evaluate.

Rules are bounded (fixed event/condition/action enums — no scripting). Writes are
administrator-only and audited; the dry-run preview is read-only and shares the exact engine.
``POST /api/automation/evaluate`` runs the scheduler's evaluation once, on demand.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, ReadUser
from app.db import get_db
from app.models.access_profile import AccessProfile
from app.models.automation import AutomationRule
from app.models.notifications import POLICY_DEFAULTS
from app.schemas.automation import (
    AutomationRuleIn,
    AutomationRuleList,
    AutomationRuleOut,
    DryRunIn,
    DryRunOut,
)
from app.services.automation import (
    dry_run,
    evaluate_pending,
    validate_rule_payload,
)

router = APIRouter(prefix="/api/automation", tags=["automation"])

KNOWN_EVENT_KEYS = frozenset(row[0] for row in POLICY_DEFAULTS)


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


def _out(rule: AutomationRule) -> AutomationRuleOut:
    return AutomationRuleOut(
        id=rule.id,
        name=rule.name,
        event_type=rule.event_type,
        condition=rule.condition,
        condition_value=rule.condition_value,
        action=rule.action,
        action_config=rule.action_config or {},
        enabled=bool(rule.enabled),
    )


async def _verify_references(
    db: AsyncSession,
    *,
    event_type: str,
    condition: str,
    condition_value: dict[str, Any] | None,
    action: str,
    action_config: dict[str, Any],
) -> None:
    """Shape + reference validation shared by create/update and the draft dry-run path."""
    error = validate_rule_payload(
        event_type=event_type,
        condition=condition,
        condition_value=condition_value,
        action=action,
        action_config=action_config,
    )
    if error:
        raise HTTPException(422, error)
    config = action_config or {}
    if action == "notify":
        key = config.get("template_event_key", "lifecycle_event")
        if key not in KNOWN_EVENT_KEYS:
            raise HTTPException(422, f"template_event_key '{key}' is not a known event key")
    elif action == "access_request":
        profile = await db.get(AccessProfile, config["access_profile_id"])
        if profile is None:
            raise HTTPException(422, "access_profile_id does not exist")
        if not profile.is_active or not profile.requestable:
            raise HTTPException(422, "access_profile_id is not requestable")
    elif action == "task":
        # A remove/grant task needs an access event with an entitlement to name; a leaver/mover/
        # joiner event carries none, so that is validated at fire time (recorded as an error).
        pass
    if condition == "source":
        from app.models.source import DataSource

        if await db.get(DataSource, condition_value["source_id"]) is None:
            raise HTTPException(422, "condition_value.source_id does not exist")


async def _load(db: AsyncSession, rule_id: int) -> AutomationRule:
    rule = await db.get(AutomationRule, rule_id)
    if rule is None:
        raise HTTPException(404, "Unknown automation rule")
    return rule


@router.get("/rules", response_model=AutomationRuleList)
async def list_rules(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> AutomationRuleList:
    rows = (await db.execute(select(AutomationRule).order_by(AutomationRule.id))).scalars().all()
    items = [_out(row) for row in rows]
    return AutomationRuleList(items=items, total=len(items))


@router.post("/rules", response_model=AutomationRuleOut, status_code=201)
async def create_rule(
    payload: AutomationRuleIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> AutomationRuleOut:
    await _verify_references(
        db,
        event_type=payload.event_type,
        condition=payload.condition,
        condition_value=payload.condition_value,
        action=payload.action,
        action_config=payload.action_config,
    )
    rule = AutomationRule(
        name=payload.name,
        event_type=payload.event_type,
        condition=payload.condition,
        condition_value=payload.condition_value,
        action=payload.action,
        action_config=payload.action_config,
        enabled=payload.enabled,
    )
    db.add(rule)
    await db.flush()
    await append_audit(
        db,
        actor=admin.username,
        action="automation.rule_create",
        entity_type="automation_rule",
        entity_id=rule.id,
        details=payload.model_dump(exclude_none=True),
        ip_address=_client_ip(request),
    )
    await db.commit()
    return _out(rule)


@router.put("/rules/{rule_id}", response_model=AutomationRuleOut)
async def update_rule(
    rule_id: int,
    payload: AutomationRuleIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> AutomationRuleOut:
    rule = await _load(db, rule_id)
    await _verify_references(
        db,
        event_type=payload.event_type,
        condition=payload.condition,
        condition_value=payload.condition_value,
        action=payload.action,
        action_config=payload.action_config,
    )
    before = _out(rule).model_dump()
    rule.name = payload.name
    rule.event_type = payload.event_type
    rule.condition = payload.condition
    rule.condition_value = payload.condition_value
    rule.action = payload.action
    rule.action_config = payload.action_config
    rule.enabled = payload.enabled
    await db.flush()
    await append_audit(
        db,
        actor=admin.username,
        action="automation.rule_update",
        entity_type="automation_rule",
        entity_id=rule.id,
        details={"before": before, "after": payload.model_dump(exclude_none=True)},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return _out(rule)


@router.delete("/rules/{rule_id}", response_model=dict[str, Any])
async def delete_rule(
    rule_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> dict[str, Any]:
    rule = await _load(db, rule_id)
    await db.delete(rule)
    await db.flush()
    await append_audit(
        db,
        actor=admin.username,
        action="automation.rule_delete",
        entity_type="automation_rule",
        entity_id=rule_id,
        details={"event_type": rule.event_type, "condition": rule.condition, "action": rule.action},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return {"ok": True}


async def _clone_name(db: AsyncSession, original: str | None) -> str:
    """A distinct derived name for a clone: ``"{original} (copy)"``, ``(copy 2)``, …"""
    base = (original or "Automation rule").strip() or "Automation rule"
    candidate = f"{base} (copy)"
    index = 2
    existing = {row for row in (await db.execute(select(AutomationRule.name))).scalars()}
    while candidate in existing:
        candidate = f"{base} (copy {index})"
        index += 1
    return candidate


@router.post("/rules/{rule_id}/clone", response_model=AutomationRuleOut, status_code=201)
async def clone_rule(
    rule_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> AutomationRuleOut:
    """Duplicate a rule into a new disabled draft; the source rule is untouched."""
    source = await _load(db, rule_id)
    cloned = AutomationRule(
        name=await _clone_name(db, source.name),
        event_type=source.event_type,
        condition=source.condition,
        condition_value=source.condition_value,
        action=source.action,
        action_config=source.action_config or {},
        enabled=False,
    )
    db.add(cloned)
    await db.flush()
    await append_audit(
        db,
        actor=admin.username,
        action="automation.rule_clone",
        entity_type="automation_rule",
        entity_id=cloned.id,
        details={"source_rule_id": source.id, "cloned_rule_id": cloned.id},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return _out(cloned)


@router.post("/rules/dry-run", response_model=DryRunOut)
async def dry_run_draft(
    payload: DryRunIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> DryRunOut:
    """Preview a draft rule (no id) or a saved ``rule_id`` — read-only, no side effects."""
    if payload.rule_id is not None:
        rule = await _load(db, payload.rule_id)
    else:
        if payload.event_type is None or payload.condition is None or payload.action is None:
            raise HTTPException(
                422, "event_type, condition and action are required for a draft rule"
            )
        await _verify_references(
            db,
            event_type=payload.event_type,
            condition=payload.condition,
            condition_value=payload.condition_value,
            action=payload.action,
            action_config=payload.action_config or {},
        )
        rule = AutomationRule(
            name=payload.name,
            event_type=payload.event_type,
            condition=payload.condition,
            condition_value=payload.condition_value,
            action=payload.action,
            action_config=payload.action_config or {},
            enabled=payload.enabled if payload.enabled is not None else True,
        )
    result = await dry_run(
        db,
        rule,
        event_type=rule.event_type,
        limit=payload.limit,
        from_occurred=payload.from_occurred,
        to_occurred=payload.to_occurred,
    )
    return DryRunOut(
        scanned=result["scanned"],
        matches=result["matches"],
        would_fire=result["would_fire"],
    )


@router.post("/rules/{rule_id}/dry-run", response_model=DryRunOut)
async def dry_run_saved(
    rule_id: int,
    payload: DryRunIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> DryRunOut:
    """Preview a saved rule over recent events — read-only."""
    rule = await _load(db, rule_id)
    result = await dry_run(
        db,
        rule,
        event_type=rule.event_type,
        limit=payload.limit,
        from_occurred=payload.from_occurred,
        to_occurred=payload.to_occurred,
    )
    return DryRunOut(
        scanned=result["scanned"],
        matches=result["matches"],
        would_fire=result["would_fire"],
    )


@router.post("/evaluate", response_model=dict[str, Any])
async def evaluate(
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> dict[str, Any]:
    """Run the automation evaluation once, on demand (no need to wait for the tick)."""
    counts = await evaluate_pending(db)
    await db.commit()
    return counts
