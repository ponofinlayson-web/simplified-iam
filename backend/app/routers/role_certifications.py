"""Role certification endpoints: create, review queue, decide, complete."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.audit import append_audit
from app.core.auth import AdminUser, CurrentUser
from app.db import get_db
from app.models.business_role import BusinessRole
from app.models.mixins import utcnow
from app.models.role_certification import RoleCertification, RoleCertificationItem
from app.schemas.role_certification import (
    RoleCertificationCreate,
    RoleCertificationDecide,
    RoleCertificationItemOut,
    RoleCertificationOut,
)
from app.services.business_roles import resolve_members
from app.services.requests.common import actor_identity

router = APIRouter(prefix="/api/role-certifications", tags=["role-certifications"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


def _item_out(item: RoleCertificationItem) -> RoleCertificationItemOut:
    return RoleCertificationItemOut(
        id=item.id,
        identity_id=item.identity_id,
        decision=item.decision,
        comment=item.comment,
        decided_at=item.decided_at,
        decided_by=item.decided_by,
        identity_display_name=item.identity.display_name if item.identity else None,
        identity_username=item.identity.username if item.identity else "",
    )


def _cert_out(certification: RoleCertification) -> RoleCertificationOut:
    items = certification.items or []
    return RoleCertificationOut(
        id=certification.id,
        business_role_id=certification.business_role_id,
        name=certification.name,
        description=certification.description,
        status=certification.status,
        reviewer_identity_id=certification.reviewer_identity_id,
        due_at=certification.due_at,
        created_by=certification.created_by,
        completed_at=certification.completed_at,
        total=len(items),
        pending=sum(1 for item in items if item.decision == "pending"),
        kept=sum(1 for item in items if item.decision == "keep"),
        removed=sum(1 for item in items if item.decision == "remove"),
        items=[_item_out(item) for item in items],
    )


async def _load(db: AsyncSession, certification_id: int) -> RoleCertification:
    certification = await db.scalar(
        select(RoleCertification)
        .options(selectinload(RoleCertification.items))
        .where(RoleCertification.id == certification_id)
    )
    if certification is None:
        raise HTTPException(status_code=404, detail="Role certification not found")
    return certification


@router.get("", response_model=list[RoleCertificationOut])
async def list_certifications(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: CurrentUser,
) -> list[RoleCertificationOut]:
    """List role certifications."""
    rows = (
        (
            await db.execute(
                select(RoleCertification)
                .options(selectinload(RoleCertification.items))
                .order_by(RoleCertification.id.desc())
            )
        )
        .scalars()
        .all()
    )
    return [_cert_out(certification) for certification in rows]


@router.post("", response_model=RoleCertificationOut, status_code=201)
async def create_certification(
    payload: RoleCertificationCreate,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> RoleCertificationOut:
    """Create a certification that snapshots the role's current members as review items."""
    role = await db.get(BusinessRole, payload.business_role_id)
    if role is None:
        raise HTTPException(status_code=404, detail="Business role not found")
    certification = RoleCertification(
        business_role_id=role.id,
        name=payload.name,
        description=payload.description,
        reviewer_identity_id=payload.reviewer_identity_id,
        due_at=payload.due_at,
        created_by=admin.username,
        status="draft",
    )
    db.add(certification)
    await db.flush()
    for identity, _source in await resolve_members(db, role):
        db.add(
            RoleCertificationItem(
                certification_id=certification.id,
                identity_id=identity.id,
                decision="pending",
            )
        )
    await append_audit(
        db,
        actor=admin.username,
        action="role_certification.create",
        entity_type="role_certification",
        entity_id=certification.id,
        details={"business_role_id": role.id, "name": certification.name},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return _cert_out(await _load(db, certification.id))


@router.get("/{certification_id}", response_model=RoleCertificationOut)
async def get_certification(
    certification_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: CurrentUser,
) -> RoleCertificationOut:
    """Return one role certification with its items."""
    return _cert_out(await _load(db, certification_id))


@router.post("/{certification_id}/start", response_model=RoleCertificationOut)
async def start_certification(
    certification_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> RoleCertificationOut:
    """Activate a draft certification."""
    certification = await _load(db, certification_id)
    if certification.status != "draft":
        raise HTTPException(status_code=409, detail=f"This certification is {certification.status}")
    certification.status = "active"
    await append_audit(
        db,
        actor=admin.username,
        action="role_certification.start",
        entity_type="role_certification",
        entity_id=certification.id,
        details={"name": certification.name},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return _cert_out(await _load(db, certification_id))


async def _may_decide(
    db: AsyncSession, certification: RoleCertification, user: CurrentUser
) -> None:
    if user.role == "admin":
        return
    actor = await actor_identity(db, user)
    if actor is None or actor.id != certification.reviewer_identity_id:
        raise HTTPException(
            status_code=403, detail="Only the assigned reviewer or an administrator may decide"
        )


@router.post("/{certification_id}/items/{item_id}/decide", response_model=RoleCertificationOut)
async def decide_item(
    certification_id: int,
    item_id: int,
    payload: RoleCertificationDecide,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
) -> RoleCertificationOut:
    """Decide one member (``remove`` requires a comment)."""
    certification = await _load(db, certification_id)
    await _may_decide(db, certification, user)
    if certification.status != "active":
        raise HTTPException(status_code=409, detail=f"This certification is {certification.status}")
    item = await db.get(RoleCertificationItem, item_id)
    if item is None or item.certification_id != certification.id:
        raise HTTPException(status_code=404, detail="Certification item not found")
    if item.decision != "pending":
        raise HTTPException(status_code=409, detail="This item was already decided")
    if payload.decision == "remove" and not (payload.comment or "").strip():
        raise HTTPException(status_code=400, detail="A comment is required to remove a member")
    item.decision = payload.decision
    item.comment = (payload.comment or "").strip() or None
    item.decided_at = utcnow()
    item.decided_by = user.username
    await append_audit(
        db,
        actor=user.username,
        action="role_certification.decide",
        entity_type="role_certification",
        entity_id=certification.id,
        details={
            "item_id": item.id,
            "identity_id": item.identity_id,
            "decision": payload.decision,
            "comment": item.comment,
        },
        ip_address=_client_ip(request),
    )
    if payload.decision == "remove":
        await _drop_manual_membership(db, certification.business_role_id, item.identity_id, user)
    await db.commit()
    return _cert_out(await _load(db, certification_id))


async def _drop_manual_membership(
    db: AsyncSession, business_role_id: int, identity_id: int, user: CurrentUser
) -> None:
    """A ``remove`` decision drops a manual membership (rule-based membership stays)."""
    role = await db.get(BusinessRole, business_role_id)
    if role is None:
        return
    identity = next((member for member in role.members if member.id == identity_id), None)
    if identity is None:
        return
    role.members.remove(identity)
    await append_audit(
        db,
        actor=user.username,
        action="business_role.member_remove",
        entity_type="business_role",
        entity_id=role.id,
        details={"name": role.name, "identity_id": identity_id, "via": "role_certification"},
        ip_address=None,
    )


@router.post("/{certification_id}/complete", response_model=RoleCertificationOut)
async def complete_certification(
    certification_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> RoleCertificationOut:
    """Complete a certification whose items are all decided."""
    certification = await _load(db, certification_id)
    if certification.status != "active":
        raise HTTPException(status_code=409, detail=f"This certification is {certification.status}")
    if any(item.decision == "pending" for item in certification.items):
        raise HTTPException(status_code=409, detail="Every item must be decided before completion")
    certification.status = "completed"
    certification.completed_at = utcnow()
    await append_audit(
        db,
        actor=admin.username,
        action="role_certification.complete",
        entity_type="role_certification",
        entity_id=certification.id,
        details={"name": certification.name},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return _cert_out(await _load(db, certification_id))


@router.delete("/{certification_id}", status_code=204)
async def delete_certification(
    certification_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> None:
    """Delete a draft or cancelled certification."""
    certification = await _load(db, certification_id)
    if certification.status not in ("draft", "cancelled"):
        raise HTTPException(
            status_code=409, detail="Only draft or cancelled certifications can be deleted"
        )
    await append_audit(
        db,
        actor=admin.username,
        action="role_certification.delete",
        entity_type="role_certification",
        entity_id=certification.id,
        details={"name": certification.name},
        ip_address=_client_ip(request),
    )
    await db.delete(certification)
    await db.commit()
