"""Separation-of-duties policies (``/api/policies…``) and the what-if check."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, CurrentUser, ReadUser
from app.db import get_db
from app.models.identity import Identity
from app.models.sod import PolicyViolation, SodPolicy
from app.schemas.requests import PolicyCheckIn, PolicyCheckOut
from app.schemas.sod import (
    PolicyExampleOut,
    SodEvaluateOut,
    SodPolicyCreate,
    SodPolicyList,
    SodPolicyOut,
    SodPolicyUpdate,
    ViolationList,
)
from app.services.sod.evaluation import evaluate_all
from app.services.sod.matching import SideMember, parse_side, resolve_side
from app.services.sod.preventive import check_additions

router = APIRouter(prefix="/api/policies", tags=["sod-policies"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


def _member_out(member: SideMember) -> dict[str, Any]:
    row: dict[str, Any] = {
        "type": member.type,
        "ref": member.ref,
        "label": member.label,
        "found": member.found,
        "entitlement_count": len(member.entitlement_ids),
    }
    kind, _, key = member.ref.partition(":")
    if kind == "entitlement":
        row["entitlement_id"] = int(key)
    elif kind == "access_profile":
        row["access_profile_id"] = int(key)
    elif kind == "catalog_role_id":
        row["catalog_role_id"] = int(key)
    else:
        row["catalog_key"] = key
    return row


async def _policy_out(db: AsyncSession, policy: SodPolicy) -> SodPolicyOut:
    side_a = await resolve_side(db, parse_side(policy.side_a))
    side_b = await resolve_side(db, parse_side(policy.side_b))
    rows = await db.execute(
        select(PolicyViolation.status, func.count())
        .where(PolicyViolation.policy_id == policy.id)
        .group_by(PolicyViolation.status)
    )
    counts = {status: int(count) for status, count in rows.all()}
    owner_name = None
    if policy.owner_identity_id is not None:
        owner = await db.get(Identity, policy.owner_identity_id)
        owner_name = (owner.display_name or owner.username) if owner else None
    return SodPolicyOut(
        id=policy.id,
        name=policy.name,
        description=policy.description,
        severity=policy.severity,
        enforcement=policy.enforcement,
        is_active=policy.is_active,
        owner_identity_id=policy.owner_identity_id,
        owner_name=owner_name,
        side_a=[_member_out(member) for member in side_a.members],
        side_b=[_member_out(member) for member in side_b.members],
        source_scope=policy.source_scope,
        is_example=policy.is_example,
        created_by=policy.created_by,
        last_evaluated_at=policy.last_evaluated_at,
        created_at=policy.created_at,
        updated_at=policy.updated_at,
        open_violations=counts.get("open", 0),
        acknowledged_violations=counts.get("acknowledged", 0),
        violation_counts={
            "open": counts.get("open", 0),
            "acknowledged": counts.get("acknowledged", 0),
        },
    )


async def _load(db: AsyncSession, policy_id: int) -> SodPolicy:
    policy = await db.get(SodPolicy, policy_id)
    if policy is None:
        raise HTTPException(status_code=404, detail="Policy not found")
    return policy


async def _validate_sides(db: AsyncSession, side_a: list[Any], side_b: list[Any]) -> None:
    """Both sides non-empty and disjoint (by the entitlement ids they resolve to)."""
    if not side_a or not side_b:
        raise HTTPException(status_code=400, detail="Both sides of a policy must have a member")
    a = await resolve_side(db, [member.model_dump(exclude_none=True) for member in side_a])
    b = await resolve_side(db, [member.model_dump(exclude_none=True) for member in side_b])
    overlap = a.entitlement_ids & b.entitlement_ids
    if overlap:
        raise HTTPException(status_code=400, detail="The two sides of a policy must be disjoint")


async def _evaluate_policy(db: AsyncSession, policy: SodPolicy) -> None:
    from app.services.policy_hooks import after_access_change

    await after_access_change(db, policy_ids=[policy.id], include_risk=False)


# ---- policies ------------------------------------------------------------------------------------


@router.get("", response_model=SodPolicyList)
async def list_policies(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: ReadUser,
    active: bool | None = None,
    q: str | None = None,
) -> SodPolicyList:
    query = select(SodPolicy).order_by(SodPolicy.name)
    if active is not None:
        query = query.where(SodPolicy.is_active.is_(active))
    if q:
        like = f"%{q.strip()}%"
        query = query.where(or_(SodPolicy.name.ilike(like), SodPolicy.description.ilike(like)))
    policies = (await db.execute(query)).scalars().all()
    items = [await _policy_out(db, policy) for policy in policies]
    return SodPolicyList(items=items, total=len(items))


@router.get("/examples", response_model=list[PolicyExampleOut])
async def list_examples(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: ReadUser,
) -> list[PolicyExampleOut]:
    from app.services.sod.starter import load_examples

    by_name = {
        name: int(policy_id)
        for name, policy_id in (await db.execute(select(SodPolicy.name, SodPolicy.id))).all()
    }
    return [
        PolicyExampleOut(**{**example, "active_policy_id": by_name.get(example["name"])})
        for example in load_examples()
    ]


@router.post("/evaluate", response_model=SodEvaluateOut)
async def evaluate_policies(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
    policy_id: int | None = None,
    identity_id: int | None = None,
) -> SodEvaluateOut:
    identity_ids = {identity_id} if identity_id is not None else None
    results = await evaluate_all(
        db, policy_ids=[policy_id] if policy_id is not None else None, identity_ids=identity_ids
    )
    opened = sum(result.opened for result in results)
    updated = sum(result.updated for result in results)
    resolved = sum(result.resolved for result in results)
    await append_audit(
        db,
        actor=admin.username,
        action="policy.evaluate",
        entity_type="sod_policy",
        entity_id=policy_id or 0,
        details={
            "policies": len(results),
            "opened": opened,
            "updated": updated,
            "resolved": resolved,
            "identity_id": identity_id,
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    identities = int(await db.scalar(select(func.count()).select_from(Identity)) or 0)
    return SodEvaluateOut(
        policies_evaluated=len(results),
        violations_opened=opened,
        violations_updated=updated,
        violations_resolved=resolved,
        identity_count=identities,
    )


async def _own_identity_id(db: AsyncSession, user) -> int | None:
    from app.services.requests.common import actor_identity_id

    return await actor_identity_id(db, user)


@router.post("/check", response_model=PolicyCheckOut)
async def check_policy(
    payload: PolicyCheckIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
) -> PolicyCheckOut:
    """What-if: the conflicts a grant would cause. Reviewers may check only their own identity."""
    own = await _own_identity_id(db, user)
    identity_id = payload.identity_id
    if identity_id is None:
        identity_id = own
    if identity_id is None:
        raise HTTPException(status_code=422, detail="identity_id is required")
    if user.role not in ("admin", "auditor") and identity_id != own:
        raise HTTPException(status_code=403, detail="You may only check your own access")
    entitlement_ids = set(payload.entitlement_ids or [])
    profile_ids = {payload.access_profile_id} if payload.access_profile_id is not None else set()
    check = await check_additions(
        db,
        identity_id=identity_id,
        added_entitlement_ids=entitlement_ids,
        added_profile_ids=profile_ids,
    )
    return PolicyCheckOut(
        blocked=check.blocked,
        violations=check.conflicts,
        warnings=check.warning,
    )


@router.post("", response_model=SodPolicyOut, status_code=201)
async def create_policy(
    payload: SodPolicyCreate,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> SodPolicyOut:
    await _validate_sides(db, payload.side_a, payload.side_b)
    exists = await db.scalar(select(SodPolicy.id).where(SodPolicy.name == payload.name))
    if exists:
        raise HTTPException(status_code=409, detail="A policy with this name already exists")
    policy = SodPolicy(
        name=payload.name,
        description=payload.description,
        severity=payload.severity,
        enforcement=payload.enforcement,
        is_active=payload.is_active,
        owner_identity_id=payload.owner_identity_id,
        side_a=[member.model_dump(exclude_none=True) for member in payload.side_a],
        side_b=[member.model_dump(exclude_none=True) for member in payload.side_b],
        source_scope=payload.source_scope,
        created_by=admin.username,
    )
    db.add(policy)
    await db.flush()
    await _evaluate_policy(db, policy)
    await append_audit(
        db,
        actor=admin.username,
        action="policy.create",
        entity_type="sod_policy",
        entity_id=policy.id,
        details={
            "name": policy.name,
            "severity": policy.severity,
            "enforcement": policy.enforcement,
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    return await _policy_out(db, policy)


@router.get("/{policy_id}", response_model=SodPolicyOut)
async def get_policy(
    policy_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: ReadUser,
) -> SodPolicyOut:
    policy = await _load(db, policy_id)
    return await _policy_out(db, policy)


@router.put("/{policy_id}", response_model=SodPolicyOut)
async def update_policy(
    policy_id: int,
    payload: SodPolicyUpdate,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> SodPolicyOut:
    policy = await _load(db, policy_id)
    side_a = payload.side_a if payload.side_a is not None else None
    side_b = payload.side_b if payload.side_b is not None else None
    if side_a is not None or side_b is not None:
        await _validate_sides(
            db,
            side_a if side_a is not None else [AnyFake(m) for m in parse_side(policy.side_a)],
            side_b if side_b is not None else [AnyFake(m) for m in parse_side(policy.side_b)],
        )
    if payload.name and payload.name != policy.name:
        dup = await db.scalar(select(SodPolicy.id).where(SodPolicy.name == payload.name))
        if dup:
            raise HTTPException(status_code=409, detail="A policy with this name already exists")
    changes = payload.model_dump(exclude_unset=True, exclude_none=True)
    for key, value in changes.items():
        if key in ("side_a", "side_b"):
            members = [
                member.model_dump(exclude_none=True) for member in getattr(payload, key) or []
            ]
            setattr(policy, key, members)
        else:
            setattr(policy, key, value)
    await db.flush()
    await _evaluate_policy(db, policy)
    await append_audit(
        db,
        actor=admin.username,
        action="policy.update",
        entity_type="sod_policy",
        entity_id=policy.id,
        details={"name": policy.name, "fields": sorted(changes)},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return await _policy_out(db, policy)


class AnyFake:
    """Adapter so a stored member dict can pass through ``resolve_side`` unchanged."""

    def __init__(self, raw: dict[str, Any]) -> None:
        self._raw = raw

    def model_dump(self, exclude_none: bool = False) -> dict[str, Any]:
        return dict(self._raw)


@router.delete("/{policy_id}", status_code=204)
async def delete_policy(
    policy_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> None:
    policy = await _load(db, policy_id)
    name = policy.name
    await db.delete(policy)
    await append_audit(
        db,
        actor=admin.username,
        action="policy.delete",
        entity_type="sod_policy",
        entity_id=policy_id,
        details={"name": name},
        ip_address=_client_ip(request),
    )
    await db.commit()


@router.get("/{policy_id}/violations", response_model=ViolationList)
async def policy_violations(
    policy_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: ReadUser,
    status: str | None = None,
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> ViolationList:
    from app.routers.violations import violations_page

    await _load(db, policy_id)
    return await violations_page(db, policy_id=policy_id, status=status, limit=limit, offset=offset)
