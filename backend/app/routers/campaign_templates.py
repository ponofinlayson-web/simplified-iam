"""Campaign template endpoints: CRUD, run now, and run history (Phase J)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import append_audit
from app.core.auth import AdminUser, ReadUser
from app.db import get_db
from app.models.campaign_template import CampaignTemplate, CampaignTemplateRun
from app.schemas.campaign_template import (
    CampaignTemplateIn,
    CampaignTemplateList,
    CampaignTemplateOut,
    CampaignTemplateRunList,
    CampaignTemplateRunOut,
)
from app.services import campaign_templates as service

router = APIRouter(prefix="/api/campaign-templates", tags=["campaign-templates"])


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    return (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )


async def _audit(
    db: AsyncSession,
    request: Request,
    admin: AdminUser,
    action: str,
    template: CampaignTemplate,
    **details: object,
) -> None:
    await append_audit(
        db,
        actor=admin.username,
        action=action,
        entity_type="campaign_template",
        entity_id=template.id,
        details={"name": template.name, **details},
        ip_address=_client_ip(request),
    )


@router.get("", response_model=CampaignTemplateList)
async def list_templates(
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> CampaignTemplateList:
    """All campaign templates."""
    rows = (
        (await db.execute(select(CampaignTemplate).order_by(CampaignTemplate.name))).scalars().all()
    )
    items = [CampaignTemplateOut(**await service.template_out(db, row)) for row in rows]
    return CampaignTemplateList(items=items, total=len(items))


@router.post("", response_model=CampaignTemplateOut, status_code=201)
async def create_template(
    payload: CampaignTemplateIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> CampaignTemplateOut:
    """Create a campaign template."""
    template = CampaignTemplate(
        name=payload.name,
        description=payload.description,
        scope=payload.scope.model_dump(),
        reviewer_mode=payload.reviewer_mode,
        reviewer_identity_id=payload.reviewer_identity_id,
        fallback_reviewer_identity_id=payload.fallback_reviewer_identity_id,
        due_in_days=payload.due_in_days,
        reminder_days_before=payload.reminder_days_before,
        on_due=payload.on_due,
        recurrence=payload.recurrence,
        recurrence_day=payload.recurrence_day,
        start_enabled=payload.start_enabled,
        is_active=payload.is_active,
        next_run_at=payload.next_run_at,
        created_by=admin.username,
    )
    await service.create_template(db, template)
    await _audit(db, request, admin, "template.create", template)
    await db.commit()
    await db.refresh(template)
    return CampaignTemplateOut(**await service.template_out(db, template))


@router.get("/{template_id}", response_model=CampaignTemplateOut)
async def get_template(
    template_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
) -> CampaignTemplateOut:
    """One campaign template."""
    template = await db.get(CampaignTemplate, template_id)
    if template is None:
        raise HTTPException(status_code=404, detail="Template not found")
    return CampaignTemplateOut(**await service.template_out(db, template))


@router.put("/{template_id}", response_model=CampaignTemplateOut)
async def update_template(
    template_id: int,
    payload: CampaignTemplateIn,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> CampaignTemplateOut:
    """Update a campaign template (the schedule is recomputed)."""
    template = await db.get(CampaignTemplate, template_id)
    if template is None:
        raise HTTPException(status_code=404, detail="Template not found")
    await service.update_template(
        db,
        template,
        name=payload.name,
        description=payload.description,
        scope=payload.scope.model_dump(),
        reviewer_mode=payload.reviewer_mode,
        reviewer_identity_id=payload.reviewer_identity_id,
        fallback_reviewer_identity_id=payload.fallback_reviewer_identity_id,
        due_in_days=payload.due_in_days,
        reminder_days_before=payload.reminder_days_before,
        on_due=payload.on_due,
        recurrence=payload.recurrence,
        recurrence_day=payload.recurrence_day,
        start_enabled=payload.start_enabled,
        is_active=payload.is_active,
        next_run_at=payload.next_run_at,
    )
    await _audit(db, request, admin, "template.update", template)
    await db.commit()
    await db.refresh(template)
    return CampaignTemplateOut(**await service.template_out(db, template))


@router.delete("/{template_id}", status_code=204)
async def delete_template(
    template_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> None:
    """Delete a template (running campaigns are untouched; their provenance is nulled)."""
    template = await db.get(CampaignTemplate, template_id)
    if template is None:
        raise HTTPException(status_code=404, detail="Template not found")
    await _audit(db, request, admin, "template.delete", template)
    await db.delete(template)
    await db.commit()


@router.post("/{template_id}/run", response_model=CampaignTemplateRunOut)
async def run_template_now(
    template_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    admin: AdminUser,
) -> CampaignTemplateRunOut:
    """Run a template now (idempotent per minute)."""
    template = await db.get(CampaignTemplate, template_id)
    if template is None:
        raise HTTPException(status_code=404, detail="Template not found")
    if not template.is_active:
        raise HTTPException(status_code=409, detail="Template is disabled")
    run = await service.manual_run(db, template)
    await _audit(db, request, admin, "template.run", template, run_id=run.id)
    await db.commit()
    await db.refresh(run)
    return CampaignTemplateRunOut(**service.run_out(run))


@router.get("/{template_id}/runs", response_model=CampaignTemplateRunList)
async def list_runs(
    template_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: ReadUser,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> CampaignTemplateRunList:
    """Runs of one template, newest first."""
    template = await db.get(CampaignTemplate, template_id)
    if template is None:
        raise HTTPException(status_code=404, detail="Template not found")
    total = int(
        await db.scalar(
            select(func.count())
            .select_from(CampaignTemplateRun)
            .where(CampaignTemplateRun.template_id == template_id)
        )
        or 0
    )
    rows = (
        (
            await db.execute(
                select(CampaignTemplateRun)
                .where(CampaignTemplateRun.template_id == template_id)
                .order_by(CampaignTemplateRun.id.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return CampaignTemplateRunList(
        items=[CampaignTemplateRunOut(**service.run_out(run)) for run in rows], total=total
    )
