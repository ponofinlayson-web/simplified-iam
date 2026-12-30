"""Identity and identity-profile endpoints."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import Integer, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, CurrentUser, ReadUser
from app.db import get_db
from app.models.access_profile import AccessProfile
from app.models.account import Account
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.source import DataSource
from app.schemas.domain import (
    AccountSummary,
    IdentityCreate,
    IdentityList,
    IdentityOut,
    IdentityUpdate,
)
from app.schemas.ui import BulkItemFailed, BulkResult, IdentityBulkStateIn
from app.services.requests.common import actor_identity_id

router = APIRouter(prefix="/api/identities", tags=["identities"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


async def _identity_out(db: AsyncSession, identity: Identity) -> IdentityOut:
    count = await db.scalar(
        select(func.count()).select_from(Account).where(Account.identity_id == identity.id)
    )
    data = IdentityOut.model_validate(identity).model_dump()
    data["account_count"] = int(count or 0)
    if identity.attribute_source_id:
        source = await db.get(DataSource, identity.attribute_source_id)
        data["attribute_source_name"] = source.name if source else None
    return IdentityOut(**data)


@router.get("", response_model=IdentityList)
async def list_identities(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
    q: str | None = Query(default=None),
    lifecycle_state: str | None = Query(default=None),
    source_id: int | None = Query(default=None),
    min_risk: int | None = Query(default=None, ge=0, le=100),
    sort: str | None = Query(default=None, pattern=r"^(risk|username)$"),
    limit: int = Query(default=25, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> IdentityList:
    """Search identities with optional state/source/risk filters.

    Reviewers see themselves and their own reports (the on-behalf request scope); admins and
    auditors see every identity.
    """
    query = select(Identity)
    if user.role == "reviewer":
        own = await actor_identity_id(db, user)
        visible = [own] if own is not None else []
        query = query.where(Identity.id.in_(visible) | (Identity.manager_identity_id.in_(visible)))
    if q:
        pattern = f"%{q}%"
        query = query.where(
            Identity.username.ilike(pattern)
            | Identity.email.ilike(pattern)
            | Identity.display_name.ilike(pattern)
            | Identity.first_name.ilike(pattern)
            | Identity.last_name.ilike(pattern)
        )
    if lifecycle_state:
        query = query.where(Identity.lifecycle_state == lifecycle_state)
    if source_id:
        query = query.where(
            Identity.id.in_(
                select(Account.identity_id).where(
                    Account.source_id == source_id, Account.identity_id.is_not(None)
                )
            )
        )
    if min_risk is not None:
        query = query.where(Identity.risk_score >= min_risk)
    order = Identity.risk_score.desc() if sort == "risk" else Identity.username
    total = int(await db.scalar(select(func.count()).select_from(query.subquery())) or 0)
    rows = (await db.execute(query.order_by(order).limit(limit).offset(offset))).scalars().all()
    return IdentityList(items=[await _identity_out(db, row) for row in rows], total=total)


@router.post("", response_model=IdentityOut, status_code=201)
async def create_identity(
    payload: IdentityCreate,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> IdentityOut:
    """Create an identity manually."""
    if await db.scalar(select(Identity.id).where(Identity.username == payload.username)):
        raise HTTPException(status_code=409, detail="Username already exists")
    identity = Identity(**payload.model_dump())
    identity.lifecycle_state = payload.normalized_state()
    db.add(identity)
    await db.flush()
    await append_audit(
        db,
        actor=admin.username,
        action="identity.create",
        entity_type="identity",
        entity_id=identity.id,
        details={"username": identity.username},
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(identity)
    return await _identity_out(db, identity)


@router.patch("/bulk-state", response_model=BulkResult)
async def bulk_state(
    payload: IdentityBulkStateIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> BulkResult:
    """Bulk enable/disable identities. Non-atomic: each item runs in its own savepoint and the
    whole batch writes ONE audit entry with the per-item ``{done, failed}`` result."""
    done: list[int] = []
    failed: list[BulkItemFailed] = []
    for identity_id in payload.ids:
        try:
            async with db.begin_nested():
                identity = await db.get(Identity, identity_id)
                if identity is None:
                    raise HTTPException(status_code=404, detail="Identity not found")
                identity.is_active = payload.active
                await db.flush()
            done.append(identity_id)
        except HTTPException as exc:
            failed.append(BulkItemFailed(id=identity_id, detail=exc.detail))
        except Exception as exc:  # noqa: BLE001 - one bad item never rolls back the others
            failed.append(BulkItemFailed(id=identity_id, detail=str(exc) or exc.__class__.__name__))
    await append_audit(
        db,
        actor=admin.username,
        action="identity.bulk_state",
        entity_type="identity",
        entity_id=None,
        details={
            "active": payload.active,
            "done": done,
            "failed": [item.model_dump() for item in failed],
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    return BulkResult(done=done, failed=failed)


@router.get("/{identity_id}", response_model=IdentityOut)
async def get_identity(
    identity_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> IdentityOut:
    """Return one identity."""
    identity = await db.get(Identity, identity_id)
    if identity is None:
        raise HTTPException(status_code=404, detail="Identity not found")
    return await _identity_out(db, identity)


@router.put("/{identity_id}", response_model=IdentityOut)
async def update_identity(
    identity_id: int,
    payload: IdentityUpdate,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> IdentityOut:
    """Update an identity."""
    identity = await db.get(Identity, identity_id)
    if identity is None:
        raise HTTPException(status_code=404, detail="Identity not found")
    data = payload.model_dump(exclude_unset=True)
    if "username" in data and data["username"]:
        clash = await db.scalar(
            select(Identity.id).where(
                Identity.username == data["username"], Identity.id != identity.id
            )
        )
        if clash:
            raise HTTPException(status_code=409, detail="Username already exists")
    for field, value in data.items():
        if field == "manager_locked" or value is not None:
            setattr(identity, field, value)
    # Setting a manager by hand locks it; an explicit unlock hands it back to the source.
    if data.get("manager_identity_id") is not None and "manager_locked" not in data:
        identity.manager_locked = True
    await append_audit(
        db,
        actor=admin.username,
        action="identity.update",
        entity_type="identity",
        entity_id=identity.id,
        details={"username": identity.username, "changes": sorted(data)},
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(identity)
    # Phase I: lifecycle / is_active / account_type feed the risk signals; re-evaluate this
    # identity only (SoD is entitlement-driven and unaffected by an identity edit).
    if {"lifecycle_state", "is_active", "account_type"} & set(data):
        from app.services.policy_hooks import after_access_change

        await after_access_change(db, identity_ids={identity.id}, include_sod=False)
        await db.commit()
        await db.refresh(identity)
    return await _identity_out(db, identity)


@router.delete("/{identity_id}", status_code=204)
async def delete_identity(
    identity_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> None:
    """Delete an identity (accounts become uncorrelated)."""
    identity = await db.get(Identity, identity_id)
    if identity is None:
        raise HTTPException(status_code=404, detail="Identity not found")
    await append_audit(
        db,
        actor=admin.username,
        action="identity.delete",
        entity_type="identity",
        entity_id=identity.id,
        details={"username": identity.username},
        ip_address=_client_ip(request),
    )
    await db.delete(identity)
    await db.commit()


@router.get("/{identity_id}/risk")
async def identity_risk(
    identity_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> dict:
    """The identity's active risk signals and cached score (identity detail card)."""
    identity = await db.get(Identity, identity_id)
    if identity is None:
        raise HTTPException(status_code=404, detail="Identity not found")
    from app.models.risk import RiskSignal
    from app.services.risk.engine import SIGNAL_DESCRIPTIONS, SIGNAL_LABELS

    rows = (
        (
            await db.execute(
                select(RiskSignal)
                .where(RiskSignal.identity_id == identity_id, RiskSignal.resolved_at.is_(None))
                .order_by(RiskSignal.score.desc())
            )
        )
        .scalars()
        .all()
    )
    return {
        "identity": {
            "id": identity.id,
            "risk_score": identity.risk_score or 0,
            "risk_level": identity.risk_level or "none",
            "risk_evaluated_at": identity.risk_evaluated_at,
            "account_type": identity.account_type,
        },
        "signals": [
            {
                "signal": row.signal,
                "label": SIGNAL_LABELS.get(row.signal, row.signal),
                "description": SIGNAL_DESCRIPTIONS.get(row.signal),
                "severity": row.severity,
                "score": row.score,
                "details": row.details or {},
                "first_seen_at": row.first_seen_at,
                "last_seen_at": row.last_seen_at,
            }
            for row in rows
        ],
    }


@router.get("/{identity_id}/violations")
async def identity_violations(
    identity_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> dict:
    """The identity's open / acknowledged policy violations (identity detail section)."""
    identity = await db.get(Identity, identity_id)
    if identity is None:
        raise HTTPException(status_code=404, detail="Identity not found")
    from app.models.sod import PolicyViolation, SodPolicy

    rows = (
        await db.execute(
            select(PolicyViolation, SodPolicy.name)
            .join(SodPolicy, SodPolicy.id == PolicyViolation.policy_id)
            .where(
                PolicyViolation.identity_id == identity_id,
                PolicyViolation.status.in_(("open", "acknowledged")),
            )
            .order_by(PolicyViolation.last_seen_at.desc())
        )
    ).all()
    return {
        "items": [
            {
                "id": violation.id,
                "policy_id": violation.policy_id,
                "policy_name": policy_name,
                "severity": violation.severity,
                "status": violation.status,
                "first_seen_at": violation.first_seen_at,
                "last_seen_at": violation.last_seen_at,
                "evidence": violation.evidence or {},
            }
            for violation, policy_name in rows
        ],
        "total": len(rows),
    }


@router.get("/{identity_id}/accounts", response_model=list[AccountSummary])
async def identity_accounts(
    identity_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> list[AccountSummary]:
    """List the accounts linked to an identity."""
    rows = (
        (
            await db.execute(
                select(Account)
                .where(Account.identity_id == identity_id)
                .order_by(Account.source_id)
            )
        )
        .scalars()
        .all()
    )
    return [AccountSummary.model_validate(row) for row in rows]


@router.get("/{identity_id}/entitlements")
async def identity_entitlements(
    identity_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
) -> list[dict[str, Any]]:
    """List the entitlements held by an identity (via its accounts).

    A reviewer may read only their own identity ("own profile" in the SPEC); admins and
    auditors may read anybody.
    """
    if user.role == "reviewer" and await actor_identity_id(db, user) != identity_id:
        raise HTTPException(status_code=403, detail="You can only read your own entitlements")
    rows = (
        await db.execute(
            select(Entitlement, Account)
            .join(Account.entitlements)
            .where(Account.identity_id == identity_id)
            .order_by(Entitlement.name)
        )
    ).all()
    seen: dict[int, dict[str, Any]] = {}
    for entitlement, account in rows:
        seen.setdefault(
            entitlement.id,
            {
                "id": entitlement.id,
                "name": entitlement.name,
                "display_name": entitlement.display_name,
                "entitlement_type": entitlement.entitlement_type,
                "is_privileged": entitlement.is_privileged,
                "source_id": entitlement.source_id,
                "accounts": [],
            },
        )
        seen[entitlement.id]["accounts"].append(
            {"id": account.id, "native_id": account.native_id, "source_id": account.source_id}
        )
    return list(seen.values())


@router.get("/{identity_id}/access-profiles")
async def identity_access_profiles(
    identity_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> list[dict[str, Any]]:
    """List access profiles assigned to an identity."""
    rows = (await db.execute(select(AccessProfile).order_by(AccessProfile.name))).scalars().all()
    return [
        {
            "id": profile.id,
            "name": profile.name,
            "description": profile.description,
            "source_id": profile.source_id,
            "is_active": profile.is_active,
        }
        for profile in rows
        if any(identity.id == identity_id for identity in profile.identities)
    ]


def _details_identity_clause(db: AsyncSession, identity_id: int):
    """Audit entries whose ``details`` references the identity (``details.identity_id``).

    Dialect-neutral: Postgres reads the JSON path, SQLite uses ``json_extract`` (the column is
    stored as JSON text there).
    """
    from app.models.audit import AuditEntry

    if db.bind is not None and db.bind.dialect.name == "postgresql":
        return AuditEntry.details["identity_id"].as_integer() == identity_id
    return cast(func.json_extract(AuditEntry.details, "$.identity_id"), Integer) == identity_id


@router.get("/{identity_id}/timeline")
async def identity_timeline(
    identity_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """Merged lifecycle events + audit entries for this identity, newest first.

    Each item is tagged ``kind: "lifecycle_event" | "audit"``. Audit entries are those whose
    ``entity_type``/``entity_id`` is the identity *or* whose ``details.identity_id`` points at it.
    """
    from app.models.audit import AuditEntry
    from app.models.lifecycle import LifecycleEvent

    events = (
        (await db.execute(select(LifecycleEvent).where(LifecycleEvent.identity_id == identity_id)))
        .scalars()
        .all()
    )
    audit_rows = (
        (
            await db.execute(
                select(AuditEntry).where(
                    (
                        (AuditEntry.entity_type == "identity")
                        & (AuditEntry.entity_id == str(identity_id))
                    )
                    | _details_identity_clause(db, identity_id)
                )
            )
        )
        .scalars()
        .all()
    )

    source_ids = {event.source_id for event in events if event.source_id is not None}
    source_names: dict[int, str] = {}
    if source_ids:
        rows = await db.execute(
            select(DataSource.id, DataSource.name).where(DataSource.id.in_(source_ids))
        )
        source_names = {int(source_id): name for source_id, name in rows.all()}

    items: list[dict[str, Any]] = []
    for event in events:
        items.append(
            {
                "kind": "lifecycle_event",
                "id": event.id,
                "occurred_at": event.occurred_at.isoformat() if event.occurred_at else None,
                "event_type": event.event_type,
                "source_name": source_names.get(event.source_id),
                "privileged": bool((event.details or {}).get("privileged", False))
                if event.event_type in ("access_granted", "access_removed")
                else (
                    bool((event.details or {}).get("held_privileged", False))
                    if event.event_type == "leaver"
                    else None
                ),
                "details": event.details,
                "action": None,
                "actor": None,
                "audit_details": None,
            }
        )
    for row in audit_rows:
        items.append(
            {
                "kind": "audit",
                "id": row.id,
                "occurred_at": row.created_at.isoformat() if row.created_at else None,
                "event_type": None,
                "source_name": None,
                "privileged": None,
                "details": None,
                "action": row.action,
                "actor": row.actor,
                "audit_details": row.details,
            }
        )

    def _sort_key(item: dict[str, Any]):
        stamp = item.get("occurred_at")
        return stamp or ""

    items.sort(key=_sort_key, reverse=True)
    total = len(items)
    return {"items": items[offset : offset + limit], "total": total}
