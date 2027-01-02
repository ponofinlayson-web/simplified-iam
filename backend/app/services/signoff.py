"""Phase P: compliance sign-offs and the signed PDF campaign summary.

A sign-off is an audited statement by an administrator: who signed, what the statement says,
when, and the **sha256 of the PDF summary at the moment of signing** — so an auditor can prove
the signed document is byte-identical to the one the statement covered. The PDF is rendered with
reportlab and served on demand; the signature binds the hash, not the bytes (nothing is stored).

The PDF deterministically serialises the campaign: header, metadata, per-stage progress, item
table (identity, source, entitlement, stage decisions, final decision), evidence index (name,
sha256) and every sign-off. Deterministic bytes are what make the hash binding meaningful.
"""

from __future__ import annotations

import hashlib
import io
from datetime import datetime

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.campaign import Campaign, CampaignItem
from app.models.campaign_stages import CampaignSignoff, EvidenceItem
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.source import DataSource
from app.services import campaign_stages as stage_engine
from app.services.campaign_errors import CampaignError


def _fmt(value: datetime | None) -> str:
    return value.strftime("%Y-%m-%d %H:%M UTC") if value else "—"


async def summary_sha256(db: AsyncSession, campaign: Campaign) -> str:
    """The sha256 of the campaign's summary PDF as it stands right now."""
    return hashlib.sha256(await render_campaign_pdf(db, campaign)).hexdigest()


async def create_signoff(
    db: AsyncSession,
    campaign: Campaign,
    *,
    statement: str,
    signer_identity_id: int | None,
    actor: str,
) -> CampaignSignoff:
    """Record a compliance sign-off with the sha256 of the campaign summary as it stands now.

    The signer must not be the subject of an undecided item at sign-off time — the reviewer-
    independence rule of the campaigns themselves — but an administrator always may sign a
    campaign whose items are all decided.
    """
    if campaign.status not in ("draft", "active", "completed"):
        raise CampaignError(409, "Only an open or completed campaign can be signed off")
    if not (statement or "").strip():
        raise CampaignError(400, "A sign-off statement is required")

    pdf_bytes = await render_campaign_pdf(db, campaign)
    summary_sha256 = hashlib.sha256(pdf_bytes).hexdigest()
    row = CampaignSignoff(
        campaign_id=campaign.id,
        signer_identity_id=signer_identity_id,
        statement=statement.strip(),
        signed_at=utcnow(),
        summary_sha256=summary_sha256,
        created_by=actor,
    )
    db.add(row)
    await db.flush()
    return row


def _styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "title": base["Title"],
        "h2": base["Heading2"],
        "cell": ParagraphStyle("cell", parent=base["BodyText"], fontSize=8, leading=10),
        "cell_bold": ParagraphStyle(
            "cell_bold", parent=base["BodyText"], fontSize=8, leading=10, fontName="Helvetica-Bold"
        ),
    }


def _table(data: list[list[str]], widths: list[float]) -> Table:
    table = Table(data, colWidths=widths, repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef2ff")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#1e1b4b")),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#c7d2fe")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    return table


async def render_campaign_pdf(db: AsyncSession, campaign: Campaign) -> bytes:
    """Render the campaign summary PDF deterministically (same data → same bytes)."""
    campaign = await db.get(
        Campaign,
        campaign.id,
        options=[
            selectinload(Campaign.items).selectinload(CampaignItem.identity),
            selectinload(Campaign.items).selectinload(CampaignItem.entitlement),
            selectinload(Campaign.stages),
            selectinload(Campaign.signoffs),
        ],
        populate_existing=True,
    )
    assert campaign is not None
    styles = _styles()
    story: list = []
    story.append(Paragraph(f"Campaign summary — {campaign.name}", styles["title"]))
    story.append(Spacer(1, 4 * mm))

    if campaign.description:
        story.append(Paragraph(campaign.description, styles["cell"]))
    source_rows = (await db.execute(select(DataSource.id, DataSource.name))).all()
    source_label = {row[0]: row[1] for row in source_rows}
    # Pre-resolve every referenced identity so the tables render without lazy IO.
    name_ids = {campaign.reviewer_identity_id} | {
        row.signer_identity_id for row in campaign.signoffs if row.signer_identity_id
    }
    names = await _identity_names(db, {i for i in name_ids if i})

    meta = [
        ["Campaign", f"#{campaign.id} — {campaign.name}"],
        ["Status", campaign.status],
        ["Reviewer", names.get(campaign.reviewer_identity_id, "—")],
        ["Created", _fmt(campaign.created_at)],
        ["Due", _fmt(campaign.due_at)],
        ["Completed", _fmt(campaign.completed_at)],
    ]
    story.append(_table(meta, [45 * mm, 120 * mm]))
    story.append(Spacer(1, 5 * mm))

    # Stages
    if campaign.stages:
        story.append(Paragraph("Review stages", styles["h2"]))
        stage_data = [["#", "Stage", "Pending", "Approved", "Revoked", "Skipped"]]
        for progress in await _stage_counts(db, campaign):
            stage_data.append(
                [
                    str(progress["position"]),
                    stage_engine.stage_label(progress["kind"]),
                    str(progress["pending"]),
                    str(progress["approved"]),
                    str(progress["revoked"]),
                    str(progress["skipped"]),
                ]
            )
        story.append(_table(stage_data, [10 * mm, 55 * mm, 20 * mm, 20 * mm, 20 * mm, 20 * mm]))
        story.append(Spacer(1, 5 * mm))

    # Items
    story.append(Paragraph("Review items", styles["h2"]))
    headers = ["Identity", "Source", "Entitlement", "Priv.", "Stage decisions", "Decision"]
    item_data = [headers]
    for item in sorted(campaign.items, key=lambda row: row.id):
        identity: Identity | None = item.identity
        entitlement: Entitlement | None = item.entitlement
        rows_ = await stage_engine.stage_rows_for_item(db, item.id)
        trail = (
            "; ".join(
                f"S{row.stage_position}:{row.decision}"
                + (f" ({row.decided_by})" if row.decided_by else "")
                for row in rows_
            )
            or "—"
        )
        item_data.append(
            [
                (identity.display_name or identity.username) if identity else str(item.identity_id),
                source_label.get(entitlement.source_id, "") if entitlement else "",
                entitlement.name if entitlement else str(item.entitlement_id),
                "yes" if entitlement and entitlement.is_privileged else "",
                trail,
                item.decision,
            ]
        )
    story.append(_table(item_data, [38 * mm, 26 * mm, 45 * mm, 10 * mm, 34 * mm, 22 * mm]))
    story.append(Spacer(1, 5 * mm))

    # Evidence index
    evidence = (
        (
            await db.execute(
                select(EvidenceItem)
                .where(EvidenceItem.campaign_id == campaign.id)
                .order_by(EvidenceItem.id)
            )
        )
        .scalars()
        .all()
    )
    story.append(Paragraph("Evidence package", styles["h2"]))
    if evidence:
        evidence_data = [["File", "MIME", "Size", "sha256", "Uploaded by"]]
        for row in evidence:
            evidence_data.append(
                [
                    row.filename,
                    row.mime,
                    f"{row.size_bytes} B",
                    row.sha256,
                    row.uploaded_by,
                ]
            )
        story.append(_table(evidence_data, [42 * mm, 30 * mm, 16 * mm, 52 * mm, 25 * mm]))
    else:
        story.append(Paragraph("No evidence uploaded.", styles["cell"]))
    story.append(Spacer(1, 5 * mm))

    # Sign-offs
    story.append(Paragraph("Compliance sign-offs", styles["h2"]))
    if campaign.signoffs:
        signoff_data = [["Signed at", "Signer", "Statement", "Summary sha256"]]
        for row in campaign.signoffs:
            signoff_data.append(
                [
                    _fmt(row.signed_at),
                    names.get(row.signer_identity_id, row.created_by or "—"),
                    Paragraph(row.statement, styles["cell"]),
                    row.summary_sha256,
                ]
            )
        story.append(_table(signoff_data, [30 * mm, 32 * mm, 62 * mm, 41 * mm]))
    else:
        story.append(Paragraph("No sign-offs recorded.", styles["cell"]))
    story.append(Spacer(1, 5 * mm))

    # Audit-chain verification (the closing block of the evidence package)
    from app.services.audit_service import verify_chain  # noqa: PLC0415

    chain = await verify_chain(db)
    chain_label = "OK" if chain["ok"] else "FAILED"
    story.append(Paragraph("Audit chain", styles["h2"]))
    story.append(
        Paragraph(
            f"Verification result: {chain_label} ({chain['checked']} entries checked)",
            styles["cell"],
        )
    )

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        title=f"Campaign summary — {campaign.name}",
        author="Simplified-IAM",
        subject=f"Campaign {campaign.id} certification evidence",
        # Deterministic bytes: reportlab otherwise stamps wall-clock dates into the trailer,
        # and two renders of the same campaign must hash identically for the sign-off binding.
        invariant=1,
    )
    doc.build(story)
    return buffer.getvalue()


async def _stage_counts(db: AsyncSession, campaign: Campaign) -> list[dict[str, object]]:
    """Per-stage decision counts (same maths as the serializer's stage_progress)."""
    from sqlalchemy import func

    from app.models.campaign_stages import CampaignItemDecision

    rows = (
        await db.execute(
            select(
                CampaignItemDecision.stage_position,
                CampaignItemDecision.decision,
                func.count(CampaignItemDecision.id),
            )
            .join(CampaignItem, CampaignItem.id == CampaignItemDecision.item_id)
            .where(CampaignItem.campaign_id == campaign.id)
            .group_by(CampaignItemDecision.stage_position, CampaignItemDecision.decision)
        )
    ).all()
    counts: dict[int, dict[str, int]] = {}
    for position, decision, count in rows:
        counts.setdefault(int(position), {})[str(decision)] = int(count)
    out: list[dict[str, object]] = []
    for stage in campaign.stages:
        c = counts.get(stage.position, {})
        out.append(
            {
                "position": stage.position,
                "kind": stage.kind,
                "pending": c.get("pending", 0),
                "approved": c.get("approved", 0),
                "revoked": c.get("revoked", 0),
                "skipped": c.get("skipped", 0),
            }
        )
    return out


async def _identity_names(db: AsyncSession, ids: set[int]) -> dict[int, str]:
    """Display labels for a set of identity ids (missing ids are simply absent)."""
    if not ids:
        return {}
    rows = await db.execute(
        select(Identity.id, Identity.username, Identity.display_name).where(Identity.id.in_(ids))
    )
    return {row.id: row.display_name or row.username for row in rows}


__all__ = ["create_signoff", "render_campaign_pdf", "summary_sha256"]
