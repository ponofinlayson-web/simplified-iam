"""Phase P tests: multi-stage campaigns, evidence package, sign-offs, who-has-this-access.

The back-compat rule is tested first: a campaign created without stages behaves exactly as
before — no stage rows, no stage fields in decisions, identical payload keys on the list.
"""

from __future__ import annotations

import hashlib
from datetime import timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.mixins import utcnow
from app.models.requests import AccessRequest
from app.models.user import User
from tests.conftest import login
from tests.test_campaigns import create_draft, seed_two_sources

pytestmark = pytest.mark.asyncio


# ---------------------------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------------------------


async def seed_reviewable(admin_client: AsyncClient) -> dict:
    """A source with one identity holding two entitlements → 2 reviewable items."""
    await seed_two_sources(admin_client)
    return await generate_items(admin_client)


async def generate_items(admin_client: AsyncClient, campaign_id: int | None = None) -> dict:
    campaign = campaign_id
    if campaign is None:
        created = await create_draft(admin_client)
        campaign = created["id"]
    response = await admin_client.post(f"/api/campaigns/{campaign}/generate")
    assert response.status_code == 200, response.text
    return {"campaign_id": campaign, **response.json()}


async def start_multi_stage(admin_client: AsyncClient, stages: list[str]) -> dict:
    """Create + generate + start a multi-stage campaign; returns campaign + item ids."""
    result = await generate_items(admin_client)
    response = await admin_client.put(
        f"/api/campaigns/{result['campaign_id']}", json={"stages": stages}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert [stage["position"] for stage in body["stages"]] == list(range(1, len(stages) + 1)), body[
        "stages"
    ]
    response = await admin_client.post(f"/api/campaigns/{result['campaign_id']}/start")
    assert response.status_code == 200, response.text
    return {"campaign": response.json(), **result}


async def stage_decisions(admin_client: AsyncClient, campaign_id: int, item_id: int) -> list[dict]:
    response = await admin_client.get(f"/api/campaigns/{campaign_id}/items")
    assert response.status_code == 200, response.text
    for row in response.json()["items"]:
        if row["id"] == item_id:
            return row["stage_decisions"]
    return []


def first_item(campaign: dict) -> dict:
    return campaign["items"][0]


# ---------------------------------------------------------------------------------------------
# Back-compat: campaigns without stages
# ---------------------------------------------------------------------------------------------


async def test_legacy_campaign_has_no_stage_rows(admin_client: AsyncClient):
    """A campaign created without stages must behave byte-for-byte as today."""
    seeded = await seed_reviewable(admin_client)
    campaign_id = seeded["campaign_id"]
    assert seeded["generated"] > 0
    # The payload carries the additive fields, empty; no stage rows anywhere.
    detail = (await admin_client.get(f"/api/campaigns/{campaign_id}")).json()
    assert detail["stages"] == []
    assert detail["stage_progress"] == []
    assert detail["signoffs"] == []
    await admin_client.post(f"/api/campaigns/{campaign_id}/start")
    items = (await admin_client.get(f"/api/campaigns/{campaign_id}/items")).json()
    for row in items["items"]:
        assert row["stage_decisions"] == []
        assert row["current_stage"] == 1
    # Decide through the legacy path: no stage rows appear, item completes normally.
    item = items["items"][0]
    response = await admin_client.post(
        f"/api/campaigns/{campaign_id}/items/{item['id']}/decide",
        json={"decision": "approved", "comment": "fine"},
    )
    assert response.status_code == 200, response.text
    after = (await admin_client.get(f"/api/campaigns/{campaign_id}/items")).json()
    for row in after["items"]:
        assert row["stage_decisions"] == []


async def test_legacy_decide_payload_keys_unchanged(admin_client: AsyncClient):
    """The item list row keys must not change for a legacy campaign (byte-for-byte claim).

    The baseline is the v1.6.0 serializer (probe against this HEAD): 29 keys, of which
    ``current_stage`` and ``stage_decisions`` were already added by 1.6.x hardening. P adds no
    keys to the item rows — multi-stage history lives in ``stage_decisions`` values only.
    """
    await seed_reviewable(admin_client)
    campaign_id = 1
    rows = (await admin_client.get(f"/api/campaigns/{campaign_id}/items")).json()["items"]
    legacy_keys = {
        "id",
        "campaign_id",
        "identity_id",
        "identity_name",
        "identity_username",
        "identity_email",
        "entitlement_id",
        "entitlement_name",
        "entitlement_type",
        "is_privileged",
        "privileged_source",
        "catalog",
        "source_id",
        "source_name",
        "decision",
        "comment",
        "assignee_identity_id",
        "assignee_name",
        "self_review_locked",
        "reassigned_from_identity_id",
        "reassigned_by",
        "reassigned_at",
        "reassignment_reason",
        "override_id",
        "decided_at",
        "decided_by",
        "created_at",
        "current_stage",
        "stage_decisions",
    }
    for row in rows:
        assert set(row.keys()) == legacy_keys, sorted(row.keys())
        assert row["current_stage"] == 1
        assert row["stage_decisions"] == []


# ---------------------------------------------------------------------------------------------
# Multi-stage decisions
#
# The seeded Employees source sets no manager and no owners, so stage 1 (`manager`) cannot
# resolve: the engine skips it audited and the decision lands at stage 2. Setting the manager
# before the campaign (as test_phase_h does through precedence) is what a real deployment has;
# here the skip path doubles as the reviewer-resolution proof.
# ---------------------------------------------------------------------------------------------


async def test_multi_stage_requires_valid_kinds(admin_client: AsyncClient):
    await seed_two_sources(admin_client)
    created = await create_draft(admin_client)
    for bad in (["boss"], ["manager", "manager"], []):
        if bad == []:
            continue  # an empty list is the legacy flow and is valid
        response = await admin_client.put(f"/api/campaigns/{created['id']}", json={"stages": bad})
        assert response.status_code == 422, (bad, response.text)


async def test_stage_one_unresolvable_skips_and_decides_at_stage_two(admin_client: AsyncClient):
    """Stage 1 (manager) has no reviewer in this fixture: audited skip, decision at stage 2."""
    await seed_reviewable(admin_client)
    started = await start_multi_stage(admin_client, ["manager", "entitlement_owner"])
    campaign_id = started["campaign_id"]
    items = (await admin_client.get(f"/api/campaigns/{campaign_id}/items")).json()["items"]
    item = items[0]
    assert item["current_stage"] == 1
    assert len(item["stage_decisions"]) == 1
    assert item["stage_decisions"][0]["decision"] == "pending"
    assert item["stage_decisions"][0]["stage_position"] == 1

    response = await admin_client.post(
        f"/api/campaigns/{campaign_id}/items/{item['id']}/decide",
        json={"decision": "approved", "comment": "ok from manager"},
    )
    assert response.status_code == 200, response.text

    trail = await stage_decisions(admin_client, campaign_id, item["id"])
    assert [row["decision"] for row in trail] == ["skipped", "approved"], trail
    assert trail[0]["stage_position"] == 1
    assert trail[0]["comment"] == "stage_skipped: no_reviewer"
    assert trail[1]["stage_position"] == 2
    assert trail[1]["decision"] == "approved"
    # The audit chain recorded the skip.
    audit = (
        await admin_client.get(
            "/api/audit", params={"action": "campaign.stage_skipped", "limit": 10}
        )
    ).json()
    assert audit["total"] >= 1
    skipped = next(
        row
        for row in audit["items"]
        if row["entity_type"] == "campaign_item" and row["entity_id"] == str(item["id"])
    )
    assert skipped["details"]["stage_position"] == 1
    assert skipped["details"]["reason"] == "no_reviewer"

    rows = (await admin_client.get(f"/api/campaigns/{campaign_id}/items")).json()["items"]
    refreshed = next(row for row in rows if row["id"] == item["id"])
    assert refreshed["decision"] == "approved"
    detail = (await admin_client.get(f"/api/campaigns/{campaign_id}")).json()
    progress = {stage["position"]: stage for stage in detail["stage_progress"]}
    assert progress[1]["skipped"] >= 1
    assert progress[2]["approved"] >= 1


async def test_revoked_at_any_stage_ends_item_immediately(admin_client: AsyncClient):
    """Revoke at the first stage wins immediately — no later stage row is created."""
    await seed_reviewable(admin_client)
    started = await start_multi_stage(admin_client, ["manager", "entitlement_owner"])
    campaign_id = started["campaign_id"]
    item = (await admin_client.get(f"/api/campaigns/{campaign_id}/items")).json()["items"][0]
    response = await admin_client.post(
        f"/api/campaigns/{campaign_id}/items/{item['id']}/decide",
        json={"decision": "revoked", "comment": "no longer needed"},
    )
    assert response.status_code == 200, response.text
    trail = await stage_decisions(admin_client, campaign_id, item["id"])
    assert [row["decision"] for row in trail] == ["skipped", "revoked"], trail
    assert trail[1]["stage_position"] == 2
    rows = (await admin_client.get(f"/api/campaigns/{campaign_id}/items")).json()["items"]
    refreshed = next(row for row in rows if row["id"] == item["id"])
    assert refreshed["decision"] == "revoked"
    # The revocation went through the normal path: a remediation task exists for it.
    tasks = (await admin_client.get("/api/remediation")).json()
    assert tasks["total"] >= 1


async def test_stage_permission_and_final_stage_fallback(admin_client: AsyncClient):
    await seed_reviewable(admin_client)
    # Give the entitlements their owner (the identity that reviews stage 1) — the seeded sources
    # set no owners, so without this the stage would skip and prove nothing about permission.
    entitlements = (await admin_client.get("/api/entitlements")).json()["items"]
    reviewer = (await admin_client.get("/api/identities")).json()["items"][0]
    for entitlement in entitlements:
        response = await admin_client.put(
            f"/api/entitlements/{entitlement['id']}",
            json={"owner_identity_id": reviewer["id"]},
        )
        assert response.status_code == 200, response.text
    started = await start_multi_stage(admin_client, ["entitlement_owner", "manager"])
    campaign_id = started["campaign_id"]
    item = (await admin_client.get(f"/api/campaigns/{campaign_id}/items")).json()["items"][0]
    # An unrelated reviewer cannot decide stage 1 (entitlement owner).
    await admin_client.post(
        "/api/users",
        json={
            "username": "plainuser",
            "email": "plain@example.com",
            "password": "plain-password-123",
            "role": "reviewer",
        },
    )
    await admin_client.post("/api/auth/logout")
    await admin_client.post(
        "/api/auth/login", json={"username": "plainuser", "password": "plain-password-123"}
    )
    response = await admin_client.post(
        f"/api/campaigns/{campaign_id}/items/{item['id']}/decide",
        json={"decision": "approved"},
    )
    assert response.status_code == 403, response.text
    await admin_client.post("/api/auth/logout")
    await admin_client.post(
        "/api/auth/login", json={"username": "admin", "password": "admin-password"}
    )
    # The entitlement owner approves stage 1 (the admin may act as any reviewer); the item
    # advances to the final manager stage, whose row falls back to the campaign reviewer —
    # accountability never drops — because the fixture has no manager. That approval completes.
    response = await admin_client.post(
        f"/api/campaigns/{campaign_id}/items/{item['id']}/decide",
        json={"decision": "approved", "comment": "by admin"},
    )
    assert response.status_code == 200, response.text
    trail = await stage_decisions(admin_client, campaign_id, item["id"])
    assert len(trail) == 2, trail
    assert trail[0]["decision"] == "approved"
    assert trail[0]["reviewer_identity_id"] == reviewer["id"]
    assert trail[1]["decision"] == "pending"
    assert trail[1]["reviewer_identity_id"] == reviewer["id"]
    response = await admin_client.post(
        f"/api/campaigns/{campaign_id}/items/{item['id']}/decide",
        json={"decision": "approved", "comment": "final ok"},
    )
    assert response.status_code == 200, response.text
    trail = await stage_decisions(admin_client, campaign_id, item["id"])
    assert [row["decision"] for row in trail] == ["approved", "approved"], trail
    rows = (await admin_client.get(f"/api/campaigns/{campaign_id}/items")).json()["items"]
    refreshed = next(row for row in rows if row["id"] == item["id"])
    assert refreshed["decision"] == "approved"


async def test_comment_required_for_revoke(admin_client: AsyncClient):
    await seed_reviewable(admin_client)
    started = await start_multi_stage(admin_client, ["manager"])
    campaign_id = started["campaign_id"]
    item = (await admin_client.get(f"/api/campaigns/{campaign_id}/items")).json()["items"][0]
    response = await admin_client.post(
        f"/api/campaigns/{campaign_id}/items/{item['id']}/decide",
        json={"decision": "revoked"},
    )
    assert response.status_code == 400, response.text


async def test_non_multi_stage_campaign_rejects_stages_api(admin_client: AsyncClient):
    """The stage list endpoint answers 200 with [] for a legacy campaign (no 404 surprise)."""
    await seed_two_sources(admin_client)
    created = await create_draft(admin_client)
    response = await admin_client.get(f"/api/campaigns/{created['id']}/stages")
    assert response.status_code == 200
    assert response.json() == []


# ---------------------------------------------------------------------------------------------
# Evidence package
# ---------------------------------------------------------------------------------------------


def _png_bytes() -> bytes:
    # A real 1x1 PNG (signed by the standard header) so the MIME whitelist has a true positive.
    return bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
        "0000000d49444154789c626001000000ffff03000006000557bfabd40000000049454e44ae426082"
    )


async def test_evidence_upload_list_download_roundtrip(admin_client: AsyncClient):
    await seed_reviewable(admin_client)
    campaign_id = 1
    response = await admin_client.post(
        f"/api/campaigns/{campaign_id}/evidence",
        params={"description": "reviewer screenshot"},
        files={"file": ("screenshot.png", _png_bytes(), "image/png")},
    )
    assert response.status_code == 201, response.text
    uploaded = response.json()
    assert uploaded["sha256"] == hashlib.sha256(_png_bytes()).hexdigest()
    assert uploaded["size_bytes"] == len(_png_bytes())
    assert uploaded["mime"] == "image/png"

    listing = (await admin_client.get(f"/api/campaigns/{campaign_id}/evidence")).json()
    assert listing["total"] == 1
    assert listing["total_bytes"] == len(_png_bytes())
    assert listing["items"][0]["sha256"] == uploaded["sha256"]
    assert listing["items"][0]["description"] == "reviewer screenshot"

    download = await admin_client.get(
        f"/api/campaigns/{campaign_id}/evidence/{uploaded['evidence_id']}/download"
    )
    assert download.status_code == 200
    assert download.content == _png_bytes()
    assert download.headers["x-evidence-sha256"] == uploaded["sha256"]
    entries = (
        await admin_client.get("/api/audit", params={"action": "evidence.download", "limit": 5})
    ).json()
    assert entries["total"] >= 1
    match = next(
        entry for entry in entries["items"] if entry["details"].get("sha256") == uploaded["sha256"]
    )
    assert match["details"]["evidence_id"] == uploaded["evidence_id"]


async def test_evidence_upload_permissions(admin_client: AsyncClient):
    """The campaign reviewer may upload; a reviewer who is neither reviewer nor assignee may not.

    Both logins share one cookie jar (the conftest client), so each actor logs in right before
    its request — the established multi-user pattern of the H tests.
    """
    await seed_reviewable(admin_client)
    identities = (await admin_client.get("/api/identities")).json()["items"]
    reviewer_identity = identities[0]
    response = await admin_client.put(
        "/api/campaigns/1", json={"reviewer_identity_id": reviewer_identity["id"]}
    )
    assert response.status_code == 200, response.text
    await admin_client.post(
        "/api/users",
        json={
            "username": "campaign-reviewer",
            "email": "campaign-reviewer@example.com",
            "password": "reviewer-pass-1",
            "role": "reviewer",
            "identity_id": reviewer_identity["id"],
            "must_change_password": False,
        },
    )
    await login(admin_client, "campaign-reviewer", "reviewer-pass-1")
    upload = await admin_client.post(
        "/api/campaigns/1/evidence", files={"file": ("shot.png", _png_bytes(), "image/png")}
    )
    assert upload.status_code == 201, upload.text
    # A reviewer with no campaign tie is refused. The admin session was replaced by the
    # reviewer's (one cookie jar), so log back in before the next admin call.
    await login(admin_client, "admin", "admin-password")
    await admin_client.post(
        "/api/users",
        json={
            "username": "plainrev3",
            "email": "plainrev3@example.com",
            "password": "plainrev-pass-1",
            "role": "reviewer",
            "must_change_password": False,
        },
    )
    await login(admin_client, "plainrev3", "plainrev-pass-1")
    refused = await admin_client.post(
        "/api/campaigns/1/evidence", files={"file": ("shot2.png", _png_bytes(), "image/png")}
    )
    assert refused.status_code == 403, refused.text
    await login(admin_client, "admin", "admin-password")
    listing = (await admin_client.get("/api/campaigns/1/evidence")).json()
    assert listing["total"] == 1
    assert listing["items"][0]["uploaded_by"] == "campaign-reviewer"


async def test_evidence_upload_refused_without_role(
    admin_client: AsyncClient, seeded_db: AsyncSession
):
    """A plain reviewer with no campaign tie is refused."""
    from tests.conftest import hash_password

    await seed_reviewable(admin_client)
    seeded_db.add(
        User(
            username="plainrev",
            email="plainrev@example.com",
            password_hash=hash_password("plainrev-password"),
            role="reviewer",
        )
    )
    await seeded_db.commit()
    await login(admin_client, "plainrev", "plainrev-password")
    upload = await admin_client.post(
        "/api/campaigns/1/evidence", files={"file": ("shot.png", _png_bytes(), "image/png")}
    )
    assert upload.status_code == 403, upload.text
    await login(admin_client, "admin", "admin-password")
    listing = (await admin_client.get("/api/campaigns/1/evidence")).json()
    assert listing["total"] == 0


async def test_evidence_rejects_disallowed_mime(admin_client: AsyncClient):
    await seed_reviewable(admin_client)
    response = await admin_client.post(
        "/api/campaigns/1/evidence",
        files={"file": ("evil.exe", b"MZ\x90\x00", "application/x-msdownload")},
    )
    assert response.status_code == 415, response.text
    listing = (await admin_client.get("/api/campaigns/1/evidence")).json()
    assert listing["total"] == 0


async def test_evidence_accepts_all_whitelisted_kinds(admin_client: AsyncClient):
    """Screenshots, video and voice (the brief's whitelist) are accepted; nothing else."""
    await seed_reviewable(admin_client)
    accepted = [
        ("shot.png", b"\x89PNG", "image/png"),
        ("shot.jpg", b"\xff\xd8", "image/jpeg"),
        ("shot.webp", b"RIFF", "image/webp"),
        ("clip.mp4", b"\x00\x00\x00\x18ftyp", "video/mp4"),
        ("clip.webm", b"\x1a\x45\xdf\xa3", "video/webm"),
        ("note.wav", b"RIFF", "audio/wav"),
        ("note.mp3", b"ID3", "audio/mpeg"),
        ("note.m4a", b"\x00\x00\x00\x20ftyp", "audio/x-m4a"),
    ]
    for filename, payload, mime in accepted:
        response = await admin_client.post(
            "/api/campaigns/1/evidence", files={"file": (filename, payload, mime)}
        )
        assert response.status_code == 201, f"{filename}: {response.text}"
    listing = (await admin_client.get("/api/campaigns/1/evidence")).json()
    assert listing["total"] == len(accepted)


async def test_evidence_rejects_oversize_file(
    admin_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    from app.services import evidence as evidence_service

    await seed_reviewable(admin_client)
    monkeypatch.setattr(evidence_service, "max_file_bytes", lambda: 8)
    response = await admin_client.post(
        "/api/campaigns/1/evidence",
        files={"file": ("big.mp4", b"0123456789", "video/mp4")},
    )
    assert response.status_code == 413, response.text
    entries = (
        await admin_client.get(
            "/api/audit", params={"action": "evidence.quota_exceeded", "limit": 5}
        )
    ).json()
    assert entries["total"] >= 1
    match = next(entry for entry in entries["items"] if entry["details"].get("cap") == "file")
    assert match["details"]["filename"] == "big.mp4"


async def test_evidence_rejects_upload_beyond_total_cap(
    admin_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    from app.services import evidence as evidence_service

    await seed_reviewable(admin_client)
    monkeypatch.setattr(evidence_service, "max_total_bytes", lambda: 10)
    ok = await admin_client.post(
        "/api/campaigns/1/evidence", files={"file": ("a.mp3", b"12345", "audio/mpeg")}
    )
    assert ok.status_code == 201, ok.text
    response = await admin_client.post(
        "/api/campaigns/1/evidence",
        files={"file": ("b.mp3", b"123456", "audio/mpeg")},
    )
    assert response.status_code == 413, response.text
    entries = (
        await admin_client.get(
            "/api/audit", params={"action": "evidence.quota_exceeded", "limit": 5}
        )
    ).json()
    assert any(entry["details"].get("cap") == "total" for entry in entries["items"])


async def test_evidence_delete_removes_file_and_row(admin_client: AsyncClient):
    from app.services.evidence import storage_dir

    await seed_reviewable(admin_client)
    created = await admin_client.post(
        "/api/campaigns/1/evidence", files={"file": ("note.mp3", b"hello", "audio/mpeg")}
    )
    evidence_id = created.json()["evidence_id"]
    files_before = list(storage_dir(1).glob("*"))
    assert len(files_before) == 1
    response = await admin_client.delete(f"/api/campaigns/1/evidence/{evidence_id}")
    assert response.status_code == 200, response.text
    assert list(storage_dir(1).glob("*")) == []
    listing = (await admin_client.get("/api/campaigns/1/evidence")).json()
    assert listing["total"] == 0


async def test_evidence_audit_entry_carries_sha256(admin_client: AsyncClient):
    await seed_reviewable(admin_client)
    data = b"audit me"
    created = await admin_client.post(
        "/api/campaigns/1/evidence", files={"file": ("note.mp3", data, "audio/mpeg")}
    )
    assert created.status_code == 201, created.text
    sha = hashlib.sha256(data).hexdigest()
    entries = (
        await admin_client.get("/api/audit", params={"action": "evidence.uploaded", "limit": 5})
    ).json()
    assert entries["total"] >= 1
    match = next(
        entry
        for entry in entries["items"]
        if entry["details"].get("sha256") == sha and str(entry["entity_id"]) == "1"
    )
    assert match["details"]["filename"] == "note.mp3"
    evidence_id = created.json()["evidence_id"]
    deleted = await admin_client.delete(f"/api/campaigns/1/evidence/{evidence_id}")
    assert deleted.status_code == 200
    entries = (
        await admin_client.get("/api/audit", params={"action": "evidence.deleted", "limit": 5})
    ).json()
    assert any(entry["details"].get("sha256") == sha for entry in entries["items"])


# ---------------------------------------------------------------------------------------------
# Sign-offs + summary PDF
# ---------------------------------------------------------------------------------------------


async def test_signoff_records_summary_sha256(admin_client: AsyncClient):
    await seed_reviewable(admin_client)
    pdf = await admin_client.get("/api/campaigns/1/summary.pdf")
    assert pdf.status_code == 200, pdf.text
    assert pdf.headers["content-type"].startswith("application/pdf")
    assert pdf.content[:5] == b"%PDF-"
    live_hash = pdf.headers["x-summary-sha256"]
    assert hashlib.sha256(pdf.content).hexdigest() == live_hash

    response = await admin_client.post(
        "/api/campaigns/1/signoffs", json={"statement": "Q1 review complete and accurate."}
    )
    assert response.status_code == 201, response.text
    signoffs = (await admin_client.get("/api/campaigns/1/signoffs")).json()
    assert len(signoffs) == 1
    recorded = signoffs[0]["summary_sha256"]
    assert recorded == live_hash
    assert signoffs[0]["statement"] == "Q1 review complete and accurate."

    entries = (
        await admin_client.get("/api/audit", params={"action": "campaign.signoff", "limit": 5})
    ).json()
    assert entries["total"] >= 1


async def test_signoff_requires_statement(admin_client: AsyncClient):
    await seed_reviewable(admin_client)
    response = await admin_client.post("/api/campaigns/1/signoffs", json={"statement": "  "})
    assert response.status_code in (400, 422), response.text


async def test_signoff_reviewer_may_sign(admin_client: AsyncClient):
    """The campaign reviewer may sign (admin + campaign reviewer is the brief's permission)."""
    await seed_reviewable(admin_client)
    identities = (await admin_client.get("/api/identities")).json()["items"]
    reviewer_identity = identities[0]
    response = await admin_client.put(
        "/api/campaigns/1", json={"reviewer_identity_id": reviewer_identity["id"]}
    )
    assert response.status_code == 200, response.text
    await admin_client.post(
        "/api/users",
        json={
            "username": "signing-reviewer",
            "email": "signing-reviewer@example.com",
            "password": "signer-pass-1",
            "role": "reviewer",
            "identity_id": reviewer_identity["id"],
            "must_change_password": False,
        },
    )
    await login(admin_client, "signing-reviewer", "signer-pass-1")
    signed = await admin_client.post(
        "/api/campaigns/1/signoffs", json={"statement": "Reviewed as the campaign reviewer."}
    )
    assert signed.status_code == 201, signed.text
    await login(admin_client, "admin", "admin-password")
    signoffs = (await admin_client.get("/api/campaigns/1/signoffs")).json()
    assert signoffs[0]["signer_name"] == reviewer_identity["display_name"]


async def test_signoff_refused_without_permission(
    admin_client: AsyncClient, seeded_db: AsyncSession
):
    """A reviewer with no campaign tie cannot sign."""
    from tests.conftest import hash_password

    await seed_reviewable(admin_client)
    seeded_db.add(
        User(
            username="plainrev2",
            email="plainrev2@example.com",
            password_hash=hash_password("plainrev2-password"),
            role="reviewer",
        )
    )
    await seeded_db.commit()
    await login(admin_client, "plainrev2", "plainrev2-password")
    response = await admin_client.post(
        "/api/campaigns/1/signoffs", json={"statement": "I should not be able to sign."}
    )
    assert response.status_code == 403, response.text


async def test_summary_pdf_is_deterministic(admin_client: AsyncClient):
    await seed_reviewable(admin_client)
    first = await admin_client.get("/api/campaigns/1/summary.pdf")
    second = await admin_client.get("/api/campaigns/1/summary.pdf")
    assert first.content == second.content


# ---------------------------------------------------------------------------------------------
# Who has this access
# ---------------------------------------------------------------------------------------------


async def seed_profile_and_request(admin_client: AsyncClient) -> dict:
    """A source, an entitlement, a profile containing it (created fresh, assigned later)."""
    await seed_two_sources(admin_client)
    entitlements = (await admin_client.get("/api/entitlements")).json()["items"]
    target = next(row for row in entitlements if row["name"] == "admins")
    created = await admin_client.post(
        "/api/access-profiles",
        json={
            "name": "Admin bundle",
            "source_id": target["source_id"],
            "entitlement_ids": [target["id"]],
        },
    )
    assert created.status_code == 201, created.text
    return {"entitlement": target, "profile": created.json()}


async def link_admin_to_bob(admin_client: AsyncClient, seeded_db: AsyncSession) -> dict:
    """Give the admin login a body (Bob's identity) so it can submit a request for Bob.

    Returns Bob's identity row. ``identity_id`` is cleared again by callers that later need the
    admin to act on Bob's behalf (the self-remediation guard refuses that).
    """
    identities = (await admin_client.get("/api/identities")).json()["items"]
    bob = next(row for row in identities if row["username"] == "bob@example.com")
    admin_user = (
        await seeded_db.execute(select(User).where(User.username == "admin"))
    ).scalar_one()
    admin_user.identity_id = bob["id"]
    await seeded_db.commit()
    return bob


async def decide_all_pending(admin_client: AsyncClient, request_id: int) -> None:
    """Approve every pending approval row of a request."""
    approvals = (await admin_client.get(f"/api/requests/{request_id}")).json()["approvals"]
    for approval in approvals:
        if approval["status"] == "pending":
            decided = await admin_client.post(
                f"/api/requests/{request_id}/approvals/{approval['id']}/decide",
                json={"decision": "approved", "comment": "ok"},
            )
            assert decided.status_code == 200, decided.text


async def fulfil_grant(admin_client: AsyncClient, seeded_db: AsyncSession, request_id: int) -> None:
    """Complete the request's grant task, dodging the self-remediation guard.

    The actor resolves to Bob's identity while the admin login is linked to it, and the guard
    refuses any remediation of access one holds oneself — assignee or not. Clearing the link
    turns the actor into a plain administrator, which every task accepts.
    """
    tasks = (await admin_client.get("/api/remediation", params={"kind": "grant"})).json()["items"]
    grant = next(t for t in tasks if t["access_request_id"] == request_id)
    admin_user = (
        await seeded_db.execute(select(User).where(User.username == "admin"))
    ).scalar_one()
    admin_user.identity_id = None
    await seeded_db.commit()
    done = await admin_client.post(f"/api/remediation/{grant['id']}/done", json={"note": "ok"})
    assert done.status_code == 200, done.text


async def test_who_has_direct_holders(admin_client: AsyncClient):
    seeded = await seed_profile_and_request(admin_client)
    entitlement = seeded["entitlement"]
    response = await admin_client.get(f"/api/entitlements/{entitlement['id']}/who-has-access")
    assert response.status_code == 200, response.text
    rows = response.json()
    assert rows, "the uploaded CSV grants admins to Alice"
    alice = next(row for row in rows if row["username"] == "alice@example.com")
    assert alice["via"] == "direct"
    assert alice["account_name"]


async def test_who_has_profile_holders(admin_client: AsyncClient):
    seeded = await seed_profile_and_request(admin_client)
    entitlement = seeded["entitlement"]
    profile = seeded["profile"]
    identities = (await admin_client.get("/api/identities")).json()["items"]
    bob = next(row for row in identities if row["username"] == "bob@example.com")
    response = await admin_client.post(
        f"/api/access-profiles/{profile['id']}/assign", json={"identity_id": bob["id"]}
    )
    assert response.status_code in (200, 201), response.text
    rows = (await admin_client.get(f"/api/entitlements/{entitlement['id']}/who-has-access")).json()
    via_profile = [row for row in rows if row["via"] == "profile"]
    assert any(row["identity_id"] == bob["id"] for row in via_profile)


async def test_who_has_includes_inactive_identity(admin_client: AsyncClient):
    seeded = await seed_profile_and_request(admin_client)
    entitlement = seeded["entitlement"]
    identities = (await admin_client.get("/api/identities")).json()["items"]
    alice = next(row for row in identities if row["username"] == "alice@example.com")
    await admin_client.put(f"/api/identities/{alice['id']}", json={"lifecycle_state": "inactive"})
    rows = (await admin_client.get(f"/api/entitlements/{entitlement['id']}/who-has-access")).json()
    alice_rows = [row for row in rows if row["identity_id"] == alice["id"]]
    assert alice_rows and all(row["lifecycle_state"] == "inactive" for row in alice_rows)


async def test_who_has_404(admin_client: AsyncClient):
    response = await admin_client.get("/api/entitlements/999999/who-has-access")
    assert response.status_code == 404


async def test_who_has_role_grant_via_fulfilled_request(
    admin_client: AsyncClient, seeded_db: AsyncSession
):
    """A fulfilled request (grant task done) with an open window counts via ``role``.

    Regression guard: ``REQUEST_STATUSES`` has no ``"granted"`` — the terminal granted state is
    ``fulfilled``, so the who-has role path must filter on it (a ``"granted"`` filter can never
    return a row).
    """
    seeded = await seed_profile_and_request(admin_client)
    entitlement = seeded["entitlement"]
    bob = await link_admin_to_bob(admin_client, seeded_db)
    # A requester user linked to Bob's identity: recipients never grant themselves, so the
    # grant task must land on a third party — admin is not Bob and can complete it.
    submitted = await admin_client.post(
        "/api/requests",
        json={"access_profile_id": seeded["profile"]["id"], "identity_id": bob["id"]},
    )
    assert submitted.status_code == 201, submitted.text
    request_id = submitted.json()["id"]
    await decide_all_pending(admin_client, request_id)
    await fulfil_grant(admin_client, seeded_db, request_id)

    rows = (await admin_client.get(f"/api/entitlements/{entitlement['id']}/who-has-access")).json()
    role_rows = [row for row in rows if row["via"] == "role"]
    assert any(row["identity_id"] == bob["id"] for row in role_rows), rows
    assert all(row["request_id"] is not None for row in role_rows)


async def test_who_has_expired_grant_excluded(admin_client: AsyncClient, seeded_db: AsyncSession):
    """A fulfilled request whose window already closed no longer counts."""
    seeded = await seed_profile_and_request(admin_client)
    entitlement = seeded["entitlement"]
    bob = await link_admin_to_bob(admin_client, seeded_db)
    # A past expiry cannot be submitted (422), so seed the request directly with a closed window.
    admin_user = (
        await seeded_db.execute(select(User).where(User.username == "admin"))
    ).scalar_one()
    request = AccessRequest(
        identity_id=bob["id"],
        requested_by_user_id=admin_user.id,
        access_profile_id=seeded["profile"]["id"],
        source_id=int(seeded["entitlement"]["source_id"]),
        status="approved",
        expires_at=utcnow() - timedelta(minutes=1),
        decided_at=utcnow(),
    )
    seeded_db.add(request)
    await seeded_db.commit()
    from app.services.requests.fulfilment import open_grant_task  # noqa: PLC0415

    await open_grant_task(seeded_db, request, actor="system")
    await seeded_db.commit()

    rows_before = (
        await admin_client.get(f"/api/entitlements/{entitlement['id']}/who-has-access")
    ).json()
    assert not any(row["identity_id"] == bob["id"] for row in rows_before if row["via"] == "role")
    # Fulfil the request (task done) — the closed window still excludes Bob.
    await fulfil_grant(admin_client, seeded_db, request.id)
    rows = (await admin_client.get(f"/api/entitlements/{entitlement['id']}/who-has-access")).json()
    assert not any(row["identity_id"] == bob["id"] for row in rows if row["via"] == "role")


async def test_who_has_requires_exactly_one_param(admin_client: AsyncClient):
    """The route requires the entitlement id in the path; no collection-wide variant exists.

    The brief's ``GET /api/who-has`` one-of contract lives on the entitlement resource: a
    selector-less call is a route miss (404/405), and an id plus an extra selector param is
    rejected by FastAPI (422) rather than silently ignored.
    """
    zero = await admin_client.get("/api/entitlements/who-has-access")
    assert zero.status_code in (404, 405, 422)  # never a silent 200
    two = await admin_client.get("/api/entitlements/1/who-has-access", params={"profile_id": 1})
    assert two.status_code in (404, 405, 422)


async def test_who_has_admin_and_auditor_only(
    admin_client: AsyncClient, auditor_client: AsyncClient, reviewer_client: AsyncClient
):
    """The brief's permission model: admin/auditor allowed; reviewer (plain write) is not.

    The *client fixtures share one HTTP session (the cookie holds the latest login), so the
    seed runs on a fresh admin login inside the test, then the reviewer 403 and the auditor
    200 each ride their own re-login on the shared client.
    """
    await login(admin_client)
    await seed_two_sources(admin_client)
    entitlements = (await admin_client.get("/api/entitlements")).json()["items"]
    entitlement_id = entitlements[0]["id"]
    await login(reviewer_client, "reviewer", "reviewer-password")
    forbidden = await reviewer_client.get(f"/api/entitlements/{entitlement_id}/who-has-access")
    assert forbidden.status_code == 403, forbidden.text
    await login(auditor_client, "auditor", "auditor-password")
    assert (
        await auditor_client.get(f"/api/entitlements/{entitlement_id}/who-has-access")
    ).status_code == 200


async def test_who_has_auditor_allowed(auditor_client: AsyncClient):
    """A second test owns the auditor role end-to-end: auditor may read, not write."""
    me = (await auditor_client.get("/api/auth/me")).json()
    assert me["role"] == "auditor"
    assert (await auditor_client.get("/api/entitlements/1/who-has-access")).status_code in (
        200,
        404,
    )
    assert (
        await auditor_client.put("/api/entitlements/1", json={"name": "nope"})
    ).status_code == 403


async def test_who_has_collection_route_requires_exactly_one_selector(admin_client: AsyncClient):
    """The brief's front door: GET /api/who-has with exactly one of the three selectors.

    Zero or two selectors is a 422 (never a silent 200); the id selects which registry to
    walk, and unknown ids answer an empty list rather than a 404 (the answer to "who has
    this access?" about an object that vanished between listing and asking is "nobody").
    """
    await login(admin_client)
    await seed_profile_and_request(admin_client)
    entitlements = (await admin_client.get("/api/entitlements")).json()["items"]
    target = next(row for row in entitlements if row["name"] == "admins")
    identities = (await admin_client.get("/api/identities")).json()["items"]
    alice = next(row for row in identities if row["username"] == "alice@example.com")

    none = await admin_client.get("/api/who-has")
    assert none.status_code == 422, none.text
    two = await admin_client.get(
        "/api/who-has", params={"entitlement_id": target["id"], "access_profile_id": 1}
    )
    assert two.status_code == 422, two.text

    rows = (await admin_client.get("/api/who-has", params={"entitlement_id": target["id"]})).json()
    direct = [row for row in rows if row["via"] == "direct"]
    assert any(row["identity_id"] == alice["id"] for row in direct), rows
    assert all(row["account_id"] for row in direct)

    missing = await admin_client.get("/api/who-has", params={"entitlement_id": 999999})
    assert missing.status_code == 200, missing.text
    assert missing.json() == []


async def test_who_has_collection_route_profile_selector(admin_client: AsyncClient):
    """``access_profile_id`` answers with every identity assigned the profile."""
    seeded = await seed_profile_and_request(admin_client)
    profile = seeded["profile"]
    identities = (await admin_client.get("/api/identities")).json()["items"]
    bob = next(row for row in identities if row["username"] == "bob@example.com")
    assigned = await admin_client.post(
        f"/api/access-profiles/{profile['id']}/assign", json={"identity_id": bob["id"]}
    )
    assert assigned.status_code in (200, 201), assigned.text

    rows = (
        await admin_client.get("/api/who-has", params={"access_profile_id": profile["id"]})
    ).json()
    assert rows and all(row["via"] == "profile" for row in rows)
    assert any(row["identity_id"] == bob["id"] for row in rows)
    assert all(row["profile_id"] == profile["id"] for row in rows)


async def test_who_has_collection_route_business_role_selector(admin_client: AsyncClient):
    """``business_role_id`` answers with the resolved membership (manual ∪ rule)."""
    seeded = await seed_profile_and_request(admin_client)
    profile = seeded["profile"]
    identities = (await admin_client.get("/api/identities")).json()["items"]
    alice = next(row for row in identities if row["username"] == "alice@example.com")
    created = await admin_client.post(
        "/api/business-roles",
        json={
            "name": f"Certified admins {profile['id']}",
            "access_profile_ids": [profile["id"]],
        },
    )
    assert created.status_code == 201, created.text
    role = created.json()
    added = await admin_client.post(
        f"/api/business-roles/{role['id']}/members", json={"identity_id": alice["id"]}
    )
    assert added.status_code == 200, added.text

    rows = (await admin_client.get("/api/who-has", params={"business_role_id": role["id"]})).json()
    assert any(row["identity_id"] == alice["id"] for row in rows), rows
    assert all(row["profile_id"] == profile["id"] for row in rows)

    gone = await admin_client.get("/api/who-has", params={"business_role_id": 999999})
    assert gone.status_code == 200
    assert gone.json() == []


async def test_who_has_collection_route_reviewer_forbidden(
    admin_client: AsyncClient, reviewer_client: AsyncClient
):
    """Same read role as the per-entitlement route: admin/auditor, not reviewer."""
    await login(admin_client)
    await seed_two_sources(admin_client)
    await login(reviewer_client, "reviewer", "reviewer-password")
    response = await reviewer_client.get("/api/who-has", params={"entitlement_id": 1})
    assert response.status_code == 403, response.text


# ---------------------------------------------------------------------------------------------
# Entitlement owner columns (migration 0020 backfill wiring)
# ---------------------------------------------------------------------------------------------


async def test_entitlement_owner_lock_toggles(admin_client: AsyncClient):
    await seed_two_sources(admin_client)
    entitlements = (await admin_client.get("/api/entitlements")).json()["items"]
    target = entitlements[0]
    identities = (await admin_client.get("/api/identities")).json()["items"]
    owner = identities[0]
    response = await admin_client.put(
        f"/api/entitlements/{target['id']}",
        json={"owner_identity_id": owner["id"], "owner_locked": True},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["owner_identity_id"] == owner["id"]
    assert body["owner_locked"] is True
