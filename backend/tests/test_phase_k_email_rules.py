"""Phase K: email templates & notification rules.

Variables (role/structured/count), the medium split, scoped rule matching + recipients + RBAC,
the digest cadence/close, repeat_while_pending_gt, and branding validation/degrade.
"""

from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest
from httpx import AsyncClient
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.models.campaign import Campaign, CampaignItem
from app.models.email import EmailMessage
from app.models.entitlement import Entitlement
from app.models.identity import Identity
from app.models.mixins import utcnow
from app.models.notifications import NotificationPolicy, NotificationRule, ReminderState
from app.models.remediation import RemediationTask
from app.models.source import DataSource
from app.models.user import User
from app.schemas.email import BrandingIn
from app.schemas.governance import PolicyIn, RuleIn
from app.services.email import branding as branding_service
from app.services.email.rules import resolve_extra_recipients, rule_for
from app.services.email.variables import (
    build_event_context,
    count_context,
    entitlements_table,
    role_context,
)
from app.services.policies import notification_scan, safe_format


async def _identity(db: AsyncSession, username: str, **kw: object) -> Identity:
    identity = Identity(username=username, display_name=username.title(), is_active=True, **kw)
    db.add(identity)
    await db.flush()
    return identity


async def _user(
    db: AsyncSession,
    username: str,
    *,
    role: str = "reviewer",
    identity_id: int | None = None,
) -> User:
    user = User(
        username=username,
        email=f"{username}@example.com",
        password_hash=hash_password("password"),
        role=role,
        is_active=True,
        identity_id=identity_id,
    )
    db.add(user)
    await db.flush()
    return user


async def _source(db: AsyncSession, *, owner: Identity | None = None) -> DataSource:
    source = DataSource(
        name=f"src-{uuid4().hex[:8]}",
        source_type="delimited_file",
        owner_identity_id=owner.id if owner else None,
    )
    db.add(source)
    await db.flush()
    return source


async def _entitlement(
    db: AsyncSession, source: DataSource, name: str, *, privileged: bool = False
) -> Entitlement:
    entitlement = Entitlement(
        source_id=source.id, name=name, entitlement_type="group", is_privileged=privileged
    )
    db.add(entitlement)
    await db.flush()
    return entitlement


async def _campaign(
    db: AsyncSession,
    reviewer: Identity,
    items: list[tuple[Identity, Entitlement, str]],
    *,
    name: str = "Q1 access review",
    status: str = "active",
) -> Campaign:
    campaign = Campaign(
        name=name,
        status=status,
        reviewer_identity_id=reviewer.id,
        due_at=(utcnow() + timedelta(days=3)).replace(microsecond=0),
    )
    db.add(campaign)
    await db.flush()
    for identity, entitlement, decision in items:
        db.add(
            CampaignItem(
                campaign_id=campaign.id,
                identity_id=identity.id,
                entitlement_id=entitlement.id,
                decision=decision,
            )
        )
    await db.flush()
    return campaign


async def _rule(
    db: AsyncSession,
    event_key: str,
    scope_kind: str,
    *,
    source_id: int | None = None,
    access_profile_id: int | None = None,
    extra_recipients: list[dict] | None = None,
    subject: str | None = None,
) -> NotificationRule:
    rule = NotificationRule(
        name=f"{scope_kind}-{uuid4().hex[:6]}",
        event_key=event_key,
        scope_kind=scope_kind,
        source_id=source_id,
        access_profile_id=access_profile_id,
        extra_recipients=extra_recipients or [],
        subject=subject,
        enabled=True,
    )
    db.add(rule)
    await db.flush()
    return rule


# --------------------------------------------------------------------------------------------
# Variables
# -------------------------------------------------------------------------------------------


async def test_role_context_and_counts_for_a_campaign(db: AsyncSession) -> None:
    owner = await _identity(db, "owner")
    subject = await _identity(db, "subject")
    manager = await _identity(db, "manager")
    subject.manager_identity_id = manager.id
    await db.flush()
    reviewer = await _identity(db, "reviewer")
    source = await _source(db, owner=owner)
    entitlement_a = await _entitlement(db, source, "admins")
    entitlement_b = await _entitlement(db, source, "developers")
    campaign = await _campaign(
        db,
        reviewer,
        [(subject, entitlement_a, "pending"), (subject, entitlement_b, "approved")],
    )

    role = await role_context(db, reference_type="campaign", reference_id=campaign.id)
    assert role["reviewer_name"] == "Reviewer"
    assert role["manager_name"] == "Manager"
    assert role["source_owner_name"] == "Owner"
    assert role["technician_name"] is None  # no default technician configured
    assert role["sources"] == "all sources"  # unscoped campaign

    counts = await count_context(db, reference_type="campaign", reference_id=campaign.id)
    assert counts == {"total_count": 2, "decided_count": 1, "completion_percent": 50.0}


async def test_entitlements_table_medium_split(db: AsyncSession) -> None:
    subject = await _identity(db, "subject")
    reviewer = await _identity(db, "reviewer")
    source = await _source(db)
    entitlement = await _entitlement(db, source, "admins", privileged=True)
    campaign = await _campaign(db, reviewer, [(subject, entitlement, "pending")])

    html_out, text_out = await entitlements_table(
        db, reference_type="campaign", reference_id=campaign.id
    )
    assert "<table" in html_out and "admins" in html_out and "Yes" in html_out
    assert "<" not in text_out and "admins" in text_out and "Yes" in text_out

    # The renderer keeps HTML out of the text medium and uses the HTML sibling for html.
    ctx = await build_event_context(
        db, reference_type="campaign", reference_id=campaign.id, base={"campaign_name": "x"}
    )
    assert "<table" not in safe_format("{entitlements_table}", ctx, "text")
    assert "<table" in safe_format("{entitlements_table}", ctx, "html")


async def test_safe_format_not_set_vs_empty(db: AsyncSession) -> None:
    ctx = {"manager_name": None, "manager_email": None, "reviewer_name": "Alex"}
    assert safe_format("{manager_name}|{manager_email}", ctx) == "not set|"
    assert safe_format("{reviewer_name}", ctx) == "Alex"
    # Unknown placeholders never raise and become empty.
    assert safe_format("{missing_key}", ctx) == ""
    # A literal brace value is not re-expanded.
    assert safe_format("{reviewer_name}", {"reviewer_name": "{manager_name}"}) == "manager_name"


# --------------------------------------------------------------------------------------------
# Scoped rules
# -------------------------------------------------------------------------------------------


async def test_rule_for_most_specific_wins_and_lowest_id_tiebreak(db: AsyncSession) -> None:
    source = await _source(db)
    all_rule = await _rule(db, "remediation_open", "all", subject="all")
    source_rule = await _rule(
        db, "remediation_open", "source", source_id=source.id, subject="source"
    )
    # The source rule must beat the all rule for this source.
    assert (await rule_for(db, "remediation_open", source_id=source.id)).subject == "source"
    # A different source falls back to the all rule.
    assert (await rule_for(db, "remediation_open", source_id=9999)).subject == "all"

    # Equal specificity (two "all" rules): the lowest id wins.
    second_all = await _rule(db, "remediation_open", "all", subject="all-2")
    assert second_all.id > all_rule.id
    assert (await rule_for(db, "remediation_open", source_id=9999)).subject == "all"

    # privileged_only beats source when the reference is privileged.
    priv = await _rule(db, "remediation_open", "privileged_only", subject="priv")
    assert (
        await rule_for(db, "remediation_open", source_id=source.id, privileged=True)
    ).subject == "priv"
    assert (
        await rule_for(db, "remediation_open", source_id=source.id, privileged=False)
    ).subject == "source"
    _ = source_rule, priv


async def test_resolve_extra_recipients_role_identity_and_admin_fallback(db: AsyncSession) -> None:
    admin = await _user(db, "admin", role="admin")
    subject = await _identity(db, "subject")
    manager = await _identity(db, "manager")
    subject.manager_identity_id = manager.id
    manager_user = await _user(db, "manager", identity_id=manager.id)
    await db.flush()
    source = await _source(db)
    entitlement = await _entitlement(db, source, "admins")
    task = RemediationTask(
        identity_id=subject.id,
        entitlement_id=entitlement.id,
        source_id=source.id,
        kind="revoke",
        status="open",
    )
    db.add(task)
    await db.flush()

    rule = await _rule(
        db,
        "remediation_open",
        "source",
        source_id=source.id,
        extra_recipients=[
            {"type": "role", "role": "manager"},
            {"type": "identity", "identity_id": subject.id},
            {"type": "role", "role": "administrator"},
        ],
    )
    pairs = await resolve_extra_recipients(
        db, rule, reference_type="remediation_task", reference_id=task.id
    )
    # Manager (via routing) + subject identity + administrators.
    user_ids = {u.id for _i, u in pairs if u is not None}
    assert manager_user.id in user_ids
    assert admin.id in user_ids
    identity_ids = {i.id for i, _u in pairs if i is not None}
    assert subject.id in identity_ids


# --------------------------------------------------------------------------------------------
# Rules API: CRUD, validation, RBAC, contract
# -------------------------------------------------------------------------------------------


async def test_rules_crud_and_contract(admin_client: AsyncClient, db: AsyncSession) -> None:
    source = await _source(db)
    await db.commit()
    payload = {
        "name": "privileged review",
        "event_key": "certification_review_pending",
        "scope_kind": "source",
        "source_id": source.id,
        "extra_recipients": [{"type": "role", "role": "administrator"}],
        "subject": "Escalated: {campaign_name}",
        "enabled": True,
    }
    created = (await admin_client.post("/api/notifications/rules", json=payload)).json()
    assert created["id"] and created["subject"] == "Escalated: {campaign_name}"

    listed = (await admin_client.get("/api/notifications/rules")).json()
    assert set(listed) == {"items", "total"}
    assert listed["total"] == 1

    updated = (
        await admin_client.put(
            f"/api/notifications/rules/{created['id']}", json={**payload, "subject": None}
        )
    ).json()
    assert updated["subject"] is None

    deleted = await admin_client.delete(f"/api/notifications/rules/{created['id']}")
    assert deleted.status_code == 200
    assert (await admin_client.get("/api/notifications/rules")).json()["total"] == 0


async def test_rule_validation(admin_client: AsyncClient) -> None:
    # Validation: source scope without source_id.
    bad = await admin_client.post(
        "/api/notifications/rules",
        json={"event_key": "remediation_open", "scope_kind": "source"},
    )
    assert bad.status_code == 422


async def test_rule_rbac_and_masking(
    client: AsyncClient, seeded_db: AsyncSession, db: AsyncSession
) -> None:
    from tests.conftest import login

    await login(client)
    source = await _source(db)
    await db.commit()
    rule = await _rule(db, "remediation_open", "source", source_id=source.id, subject="secret")
    await db.commit()

    # Seed + switch to a reviewer: writes are forbidden, reads are masked.
    seeded_db.add(
        User(
            username="reviewer",
            email="reviewer@example.com",
            password_hash=hash_password("reviewer-password"),
            role="reviewer",
            is_active=True,
        )
    )
    await seeded_db.commit()
    await login(client, "reviewer", "reviewer-password")

    forbidden = await client.post(
        "/api/notifications/rules",
        json={"event_key": "remediation_open", "scope_kind": "all"},
    )
    assert forbidden.status_code == 403

    masked = (await client.get("/api/notifications/rules")).json()
    row = next(item for item in masked["items"] if item["id"] == rule.id)
    assert row["subject"] is None and row["extra_recipients"] == []
    assert row["scope_kind"] == "source"


# --------------------------------------------------------------------------------------------
# Policies: digest / repeat_while_pending_gt payloads + labels
# -------------------------------------------------------------------------------------------


async def test_policy_payload_gains_digest_and_pending_n(admin_client: AsyncClient) -> None:
    rows = (await admin_client.get("/api/notifications/policies")).json()
    row = next(r for r in rows if r["event_key"] == "certification_review_pending")
    assert "digest" in row and "repeat_while_pending_gt" in row and "repeat_while_label" in row
    updated = await admin_client.put(
        "/api/notifications/policies/certification_review_pending",
        json={**row, "digest": True, "repeat_while_pending_gt": 3},
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["digest"] is True and body["repeat_while_pending_gt"] == 3
    assert body["repeat_while_label"] == "Repeat only while pending > 3"


async def test_rule_in_schema_validation() -> None:
    RuleIn(event_key="remediation_open", scope_kind="all")
    with pytest.raises(ValidationError):
        RuleIn(event_key="remediation_open", scope_kind="source")  # missing source_id
    PolicyIn(
        enabled=True, repeat_every=1, repeat_unit="days", subject="s", intro_text="i", digest=True
    )


# --------------------------------------------------------------------------------------------
# Digest
# -------------------------------------------------------------------------------------------


async def _seed_digest_campaigns(db: AsyncSession) -> tuple[Identity, User, Campaign, Campaign]:
    reviewer = await _identity(db, "rev")
    reviewer_user = await _user(db, "rev", identity_id=reviewer.id)
    subject = await _identity(db, "subj")
    source = await _source(db)
    entitlement = await _entitlement(db, source, "admins")
    campaign_a = await _campaign(
        db, reviewer, [(subject, entitlement, "pending")], name="Campaign A"
    )
    campaign_b = await _campaign(
        db, reviewer, [(subject, entitlement, "pending")], name="Campaign B"
    )
    return reviewer, reviewer_user, campaign_a, campaign_b


async def _enable_digest(db: AsyncSession) -> None:
    policy = await db.scalar(
        select(NotificationPolicy).where(
            NotificationPolicy.event_key == "certification_review_pending"
        )
    )
    policy.digest = True
    policy.repeat_every = 1
    policy.repeat_unit = "minutes"
    await db.flush()


async def test_digest_one_mail_listing_all_open_campaigns(db: AsyncSession) -> None:
    await notification_scan(db)  # seeds policies
    reviewer, reviewer_user, campaign_a, campaign_b = await _seed_digest_campaigns(db)
    await _enable_digest(db)

    result = await notification_scan(db)
    assert result["sent"] == 1

    messages = list((await db.execute(select(EmailMessage))).scalars().all())
    digest = [m for m in messages if m.template_key == "digest"]
    assert len(digest) == 1
    body = digest[0].body_html or digest[0].body_text
    assert "Campaign A" in body and "Campaign B" in body
    assert "2 campaigns" in body
    # No per-reference reminder mail for the digest-enabled event.
    per_item = [m for m in messages if m.reference_type == "campaign"]
    assert per_item == []

    # The cadence sentinel is tracked with reference_type="digest", reference_id=0.
    state = await db.scalar(
        select(ReminderState).where(
            ReminderState.event_key == "certification_review_pending",
            ReminderState.reference_type == "digest",
            ReminderState.reference_id == 0,
            ReminderState.recipient_user_id == reviewer_user.id,
        )
    )
    assert state is not None and state.occurrence == 1


async def test_digest_closes_when_nothing_open_and_respects_pending_n(db: AsyncSession) -> None:
    await notification_scan(db)
    reviewer, reviewer_user, campaign_a, _ = await _seed_digest_campaigns(db)
    await _enable_digest(db)

    # repeat_while_pending_gt = 5 → nothing sends (2 open <= 5).
    policy = await db.scalar(
        select(NotificationPolicy).where(
            NotificationPolicy.event_key == "certification_review_pending"
        )
    )
    policy.repeat_while_pending_gt = 5
    await db.flush()
    assert (await notification_scan(db))["sent"] == 0

    # Back to default N=0 and the campaign becomes decided → the sentinel closes.
    policy.repeat_while_pending_gt = 0
    await db.flush()
    await notification_scan(db)  # sends the first digest
    for item in (await db.execute(select(CampaignItem))).scalars():
        item.decision = "approved"
    await db.flush()
    await notification_scan(db)
    state = await db.scalar(
        select(ReminderState).where(
            ReminderState.event_key == "certification_review_pending",
            ReminderState.reference_type == "digest",
            ReminderState.reference_id == 0,
            ReminderState.recipient_user_id == reviewer_user.id,
        )
    )
    assert state is not None and state.closed_at is not None


async def test_digest_reaches_identity_only_reviewer(db: AsyncSession) -> None:
    """A digest reaches an identity-only reviewer (no local login), delivered once via dedupe."""
    await notification_scan(db)
    reviewer = await _identity(db, "id-only-rev", email="idonly@example.com")
    subject = await _identity(db, "subj2")
    source = await _source(db)
    entitlement = await _entitlement(db, source, "admins")
    await _campaign(db, reviewer, [(subject, entitlement, "pending")], name="Solo")
    await _enable_digest(db)

    assert (await notification_scan(db))["sent"] == 1
    messages = list((await db.execute(select(EmailMessage))).scalars().all())
    digest = [m for m in messages if m.template_key == "digest"]
    assert len(digest) == 1
    assert "idonly@example.com" in digest[0].to
    assert "Solo" in (digest[0].body_html or digest[0].body_text)

    # A second scan must not duplicate the mail (dedupe) and must not track state (no user id).
    await notification_scan(db)
    assert (
        len(
            list(
                (
                    await db.execute(
                        select(EmailMessage).where(EmailMessage.template_key == "digest")
                    )
                )
                .scalars()
                .all()
            )
        )
        == 1
    )
    states = list(
        (await db.execute(select(ReminderState).where(ReminderState.reference_type == "digest")))
        .scalars()
        .all()
    )
    assert states == []


# --------------------------------------------------------------------------------------------
# Branding
# -------------------------------------------------------------------------------------------


def test_branding_validation() -> None:
    BrandingIn(brand_color="#4F46E5", logo_url="https://example.com/logo.png", signature="Team IAM")
    BrandingIn(brand_color="#4F46E5", logo_url="http://example.com/logo.png")  # http allowed
    with pytest.raises(ValidationError):
        BrandingIn(brand_color="#12345")  # not six hex digits
    with pytest.raises(ValidationError):
        BrandingIn(brand_color="#12345g")  # invalid hex
    with pytest.raises(ValidationError):
        BrandingIn(logo_url="ftp://example.com/x")  # scheme must be http(s)
    with pytest.raises(ValidationError):
        BrandingIn(logo_url="https://example.com/x\nBcc: x@y")  # CR/LF injection


async def test_branding_roundtrip_and_degrade(db: AsyncSession) -> None:
    assert await branding_service.load_branding(db) is None  # absent → degrade
    row = await branding_service.apply_branding(
        db,
        {"brand_color": "#4F46E5", "logo_url": "https://example.com/logo.png", "signature": "IAM"},
        actor="admin",
    )
    await db.flush()
    loaded = await branding_service.load_branding(db)
    assert loaded == {
        "brand_color": "#4F46E5",
        "logo_url": "https://example.com/logo.png",
        "signature": "IAM",
    }
    assert row.updated_by == "admin"


async def test_branding_api_validation_and_readback(admin_client: AsyncClient) -> None:
    ok = await admin_client.put(
        "/api/notifications/branding",
        json={"brand_color": "#4F46E5", "signature": "Team IAM", "logo_url": "https://x/logo.png"},
    )
    assert ok.status_code == 200, ok.text
    got = (await admin_client.get("/api/notifications/branding")).json()
    assert got["brand_color"] == "#4F46E5" and got["signature"] == "Team IAM"

    bad = await admin_client.put("/api/notifications/branding", json={"brand_color": "red"})
    assert bad.status_code == 422
