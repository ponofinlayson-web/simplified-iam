"""Phase P endpoints: campaign stages, evidence package, sign-offs and the PDF summary.

Evidence never stores bytes in the database: uploads land under ``SIA_MEDIA_DIR`` and the row
carries path + sha256. Every write is audited (``evidence.uploaded`` / ``evidence.deleted`` /
``campaign.signoff``) with the sha256 in the audit entry.
"""

from __future__ import annotations

import hashlib
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.audit import append_audit
from app.core.auth import AdminUser, CurrentUser
from app.db import get_db
from app.models.campaign import Campaign, CampaignItem
from app.models.campaign_stages import CampaignSignoff, EvidenceItem
from app.models.identity import Identity
from app.routers.campaign_items import actor_identity_id
from app.routers.campaign_serializers import campaign_out
from app.schemas.campaign import (
    CampaignOut,
    EvidenceItemOut,
    EvidenceList,
    EvidenceUploadOut,
)
from app.services import campaign_service as service
from app.services import campaign_stages as stage_engine
from app.services import evidence as evidence_service
from app.services import signoff as signoff_service
from app.services.campaign_errors import CampaignError
from app.services.evidence import EvidenceError

router = APIRouter(prefix="/api/campaigns", tags=["campaigns"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


async def _campaign(db: AsyncSession, campaign_id: int) -> Campaign:
    campaign = await db.get(Campaign, campaign_id, options=[selectinload(Campaign.stages)])
    if campaign is None:
        raise CampaignError(404, "Campaign not found")
    return campaign


# ---------------------------------------------------------------------------------------------
# Stages
# ---------------------------------------------------------------------------------------------


@router.get("/{campaign_id}/stages", response_model=list)
async def list_campaign_stages(
    campaign_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: CurrentUser,
) -> list[dict]:
    """The campaign's ordered stages (empty for a legacy single-stage campaign)."""
    campaign = await _campaign(db, campaign_id)
    return [
        {
            "position": stage.position,
            "kind": stage.kind,
            "label": stage_engine.stage_label(stage.kind),
        }
        for stage in campaign.stages
    ]


# ---------------------------------------------------------------------------------------------
# Evidence
# ---------------------------------------------------------------------------------------------


async def _assert_evidence_writer(db: AsyncSession, campaign: Campaign, user) -> None:
    """Upload permission (the brief): admin, the campaign reviewer, or an item assignee."""
    if user.role == "admin":
        return
    if user.role not in ("admin", "reviewer"):
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    actor_id = await actor_identity_id(db, user)
    # A user without an identity cannot match the reviewer or an assignee — guarding the None
    # also keeps `== None` out of the query, where SQL renders it as IS NULL and matches every
    # unassigned item.
    if actor_id is None:
        raise HTTPException(
            status_code=403,
            detail=(
                "Only an administrator, the campaign reviewer or an assignee may upload evidence"
            ),
        )
    if campaign.reviewer_identity_id and campaign.reviewer_identity_id == actor_id:
        return
    assigned = await db.scalar(
        select(CampaignItem.id).where(
            CampaignItem.campaign_id == campaign.id,
            CampaignItem.assignee_identity_id == actor_id,
        )
    )
    if assigned is not None:
        return
    raise HTTPException(
        status_code=403,
        detail="Only an administrator, the campaign reviewer or an assignee may upload evidence",
    )


def _evidence_out(row: EvidenceItem) -> EvidenceItemOut:
    return EvidenceItemOut(
        id=row.id,
        campaign_id=row.campaign_id,
        filename=row.filename,
        mime=row.mime,
        size_bytes=row.size_bytes,
        sha256=row.sha256,
        description=row.description,
        uploaded_by=row.uploaded_by,
        uploaded_at=row.created_at,
    )


@router.get("/{campaign_id}/evidence", response_model=EvidenceList)
async def list_evidence(
    campaign_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: CurrentUser,
) -> EvidenceList:
    """The campaign's evidence index (metadata only; download is a separate endpoint)."""
    await service.get_campaign(db, campaign_id)
    rows = (
        (
            await db.execute(
                select(EvidenceItem)
                .where(EvidenceItem.campaign_id == campaign_id)
                .order_by(EvidenceItem.id)
            )
        )
        .scalars()
        .all()
    )
    total_bytes = await evidence_service.campaign_bytes_used(db, campaign_id)
    return EvidenceList(
        items=[_evidence_out(row) for row in rows],
        total=len(rows),
        total_bytes=total_bytes,
    )


@router.post("/{campaign_id}/evidence", response_model=EvidenceUploadOut, status_code=201)
async def upload_evidence(
    campaign_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    file: UploadFile,
    user: CurrentUser,
    description: str | None = None,
) -> EvidenceUploadOut:
    """Upload one evidence file (MIME whitelist, per-file/total MB caps).

    The actor must be an administrator, the campaign reviewer or an item assignee. 415 on an
    unsupported media type, 413 on either cap — nothing is written when rejected, and every 413
    is audited (``evidence.quota_exceeded``) so the pressure on the quota is visible.
    """
    campaign = await service.get_campaign(db, campaign_id)
    if campaign.status not in ("active", "completed", "draft"):
        raise CampaignError(409, "Evidence can only be attached to an open or completed campaign")
    await _assert_evidence_writer(db, campaign, user)
    try:
        row = await evidence_service.store_evidence(
            db,
            campaign_id,
            file,
            uploaded_by=user.username,
            description=description,
        )
    except EvidenceError as exc:
        if exc.status_code == 413:
            await append_audit(
                db,
                actor=user.username,
                action="evidence.quota_exceeded",
                entity_type="campaign",
                entity_id=campaign_id,
                details={
                    "filename": evidence_service._sanitize_filename(file.filename or ""),
                    "mime": (file.content_type or "").split(";")[0].strip().lower(),
                    "cap": "file" if "per-file" in (exc.detail or "") else "total",
                    "limit_mb": (
                        evidence_service.max_file_bytes() // (1024 * 1024)
                        if "per-file" in (exc.detail or "")
                        else evidence_service.max_total_bytes() // (1024 * 1024)
                    ),
                },
                ip_address=_client_ip(request),
            )
            await db.commit()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    await append_audit(
        db,
        actor=user.username,
        action="evidence.uploaded",
        entity_type="campaign",
        entity_id=campaign_id,
        details={
            "evidence_id": row.id,
            "filename": row.filename,
            "mime": row.mime,
            "size_bytes": row.size_bytes,
            "sha256": row.sha256,
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    return EvidenceUploadOut(
        evidence_id=row.id,
        campaign_id=campaign_id,
        filename=row.filename,
        mime=row.mime,
        size_bytes=row.size_bytes,
        sha256=row.sha256,
    )


@router.get("/{campaign_id}/evidence/{evidence_id}/download")
async def download_evidence(
    campaign_id: int,
    evidence_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
) -> Response:
    """Download one evidence file (the sha256 lets the client verify integrity).

    Every download is audited with the hash — an auditor can prove who took a copy of what.
    """
    row = await db.get(EvidenceItem, evidence_id)
    if row is None or row.campaign_id != campaign_id:
        raise HTTPException(status_code=404, detail="Evidence item not found")
    try:
        content, mime = evidence_service.read_evidence(row)
    except EvidenceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    await append_audit(
        db,
        actor=user.username,
        action="evidence.download",
        entity_type="campaign",
        entity_id=campaign_id,
        details={"evidence_id": row.id, "filename": row.filename, "sha256": row.sha256},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return Response(
        content=content,
        media_type=mime,
        headers={
            "Content-Disposition": f'attachment; filename="{row.filename}"',
            "X-Evidence-Sha256": row.sha256,
        },
    )


@router.delete("/{campaign_id}/evidence/{evidence_id}", response_model=dict)
async def delete_evidence(
    campaign_id: int,
    evidence_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> dict:
    """Delete an evidence item (file + row); the audit entry keeps the hash for the trail."""
    row = await db.get(EvidenceItem, evidence_id)
    if row is None or row.campaign_id != campaign_id:
        raise HTTPException(status_code=404, detail="Evidence item not found")
    sha256 = row.sha256
    filename = row.filename
    await evidence_service.delete_evidence(db, row)
    await append_audit(
        db,
        actor=admin.username,
        action="evidence.deleted",
        entity_type="campaign",
        entity_id=campaign_id,
        details={"evidence_id": evidence_id, "filename": filename, "sha256": sha256},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return {"deleted": evidence_id, "sha256": sha256}


# ---------------------------------------------------------------------------------------------
# Sign-offs + summary PDF
# ---------------------------------------------------------------------------------------------


@router.get("/{campaign_id}/signoffs", response_model=list)
async def list_signoffs(
    campaign_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: CurrentUser,
) -> list[dict]:
    """The campaign's compliance sign-offs (statement + the signed summary's sha256)."""
    await service.get_campaign(db, campaign_id)
    rows = (
        (
            await db.execute(
                select(CampaignSignoff)
                .where(CampaignSignoff.campaign_id == campaign_id)
                .order_by(CampaignSignoff.id)
            )
        )
        .scalars()
        .all()
    )
    signer_ids = {row.signer_identity_id for row in rows if row.signer_identity_id}
    names = {}
    if signer_ids:
        found = (
            await db.execute(
                select(Identity.id, Identity.username, Identity.display_name).where(
                    Identity.id.in_(signer_ids)
                )
            )
        ).all()
        names = {row[0]: row[2] or row[1] for row in found}
    return [
        {
            "id": row.id,
            "campaign_id": row.campaign_id,
            "signer_identity_id": row.signer_identity_id,
            "signer_name": names.get(row.signer_identity_id) if row.signer_identity_id else None,
            "statement": row.statement,
            "signed_at": row.signed_at,
            "summary_sha256": row.summary_sha256,
            "created_by": row.created_by,
        }
        for row in rows
    ]


class SignoffIn(BaseModel):
    """Sign-off payload: a non-empty statement is required."""

    statement: str = Field(min_length=1, max_length=4000)


async def _assert_signer(db: AsyncSession, campaign: Campaign, user: CurrentUser) -> None:
    """Sign-off permission (the brief): an administrator or the campaign reviewer."""
    if user.role == "admin":
        return
    actor_id = await actor_identity_id(db, user)
    if campaign.reviewer_identity_id and campaign.reviewer_identity_id == actor_id:
        return
    raise HTTPException(status_code=403, detail="Only an administrator or the reviewer may sign")


@router.post("/{campaign_id}/signoffs", response_model=CampaignOut, status_code=201)
async def create_signoff(
    campaign_id: int,
    request: Request,
    payload: SignoffIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: CurrentUser,
) -> CampaignOut:
    """Record a compliance sign-off; the audit entry carries the signed summary's sha256."""
    campaign = await service.get_campaign(db, campaign_id)
    await _assert_signer(db, campaign, user)
    signer_id = await actor_identity_id(db, user)
    try:
        await signoff_service.create_signoff(
            db,
            campaign,
            statement=payload.statement,
            signer_identity_id=signer_id,
            actor=user.username,
        )
    except CampaignError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    await append_audit(
        db,
        actor=user.username,
        action="campaign.signoff",
        entity_type="campaign",
        entity_id=campaign_id,
        details={
            "statement": payload.statement,
            "signer_identity_id": signer_id,
            "summary_sha256": (await signoff_service.summary_sha256(db, campaign)),
        },
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(campaign)
    return await campaign_out(db, campaign)


@router.get("/{campaign_id}/summary.pdf")
async def campaign_summary_pdf(
    campaign_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: CurrentUser,
) -> Response:
    """Render the campaign summary PDF (deterministic; the sign-off hash binds these bytes)."""
    campaign = await service.get_campaign(db, campaign_id)
    pdf = await signoff_service.render_campaign_pdf(db, campaign)
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="campaign-{campaign_id}-summary.pdf"',
            "X-Summary-Sha256": hashlib.sha256(pdf).hexdigest(),
        },
    )
