"""Phase H run 2: notifications (first notice, repeats, close, one-off outcomes), technician
fallback, reassigning a locked row, recipient-cannot-close, partial hold, audit, concurrency"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app import db as app_db
from app.main import app
from app.models.notifications import ReminderState
from tests.test_phase_h2 import (
    EMPLOYEES,
    PASSWORD,
    _decide,
    _identity,
    _login,
    _logout,
    _profile,
    _row,
    _seed,
    _submit,
)

pytestmark = pytest.mark.asyncio


async def _policy_rows(ac: AsyncClient) -> dict[str, dict[str, Any]]:
    rows = (await ac.get("/api/notifications/policies")).json()
    return {row["event_key"]: row for row in rows}


async def _set_policy(ac: AsyncClient, event_key: str, **fields: Any) -> None:
    policy = (await _policy_rows(ac))[event_key]
    response = await ac.put(f"/api/notifications/policies/{event_key}", json={**policy, **fields})
    assert response.status_code == 200, response.text


async def _backdate_states(minutes: float = 2, *, reference_id: int | None = None) -> None:
    moment = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=minutes)
    async with app_db.SessionLocal() as db:
        query = select(ReminderState)
        if reference_id is not None:
            query = query.where(ReminderState.reference_id == reference_id)
        for row in (await db.execute(query)).scalars():
            row.next_due_at = moment
        await db.commit()


async def _states(ac: AsyncClient, **params: Any) -> list[dict[str, Any]]:
    response = await ac.get("/api/notifications/states", params=params)
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def _request_states(
    ac: AsyncClient, reference_id: int, event_key: str, kind: str = "access_request"
) -> list[dict[str, Any]]:
    return [
        row
        for row in await _states(ac, event_key=event_key)
        if row["reference_type"] == kind and row["reference_id"] == reference_id
    ]


async def _messages(ac: AsyncClient, **params: Any) -> list[dict[str, Any]]:
    """Delivery-log rows. The route has no reference filter, so ``reference_id`` is applied here."""
    reference_id = params.pop("reference_id", None)
    response = await ac.get("/api/email/messages", params={"limit": 200, **params})
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    if reference_id is None:
        return items
    return [row for row in items if row["reference_id"] == str(reference_id)]


async def _owner_source(ac: AsyncClient, source_id: int, owner: str) -> dict[str, Any]:
    owner_row = await _identity(ac, owner)
    response = await ac.put(
        f"/api/sources/{source_id}", json={"owner_identity_id": owner_row["id"]}
    )
    assert response.status_code == 200, response.text
    return owner_row


async def _set_routing(ac: AsyncClient, **fields: Any) -> None:
    current = (await ac.get("/api/settings/routing")).json()
    response = await ac.put("/api/settings/routing", json={**current, **fields})
    assert response.status_code == 200, response.text


async def _approve_all(
    client: AsyncClient, request: dict[str, Any], who: dict[str, str]
) -> dict[str, Any]:
    """Decide every open row with the named user (role → username). Returns the last body."""
    body = request
    for approval in request["approvals"]:
        await _logout(client)
        await _login(client, who[approval["role"]], PASSWORD)
        decided = await _decide(client, request["id"], approval["id"], "approved")
        assert decided.status_code == 200, decided.text
        body = decided.json()
    return body


async def _as_admin(client: AsyncClient) -> None:
    await _logout(client)
    await _login(client)


# --------------------------------------------------------------------------------------------
# Notifications
# -------------------------------------------------------------------------------------------


async def test_first_notice_repeat_reminder_and_close_on_decision(client: AsyncClient):
    seed = await _seed(client)
    await _owner_source(client, seed["source"]["id"], "Cara")
    await _logout(client)
    await _login(client, "bob", PASSWORD)
    request = (await _submit(client, seed["sales"]["id"])).json()
    request_id = request["id"]
    await _as_admin(client)
    # First notice: one reminder state + one mail per approver (Alice, Cara).
    states = await _request_states(client, request_id, "access_request_approval_pending")
    assert {row["recipient_username"] for row in states} == {"alice", "cara"}, states
    assert all(row["occurrence"] == 1 for row in states)
    first_mail = [m for m in await _messages(client) if m["reference_id"] == str(request_id)]
    assert len(first_mail) == 2, first_mail
    assert all(m["subject"].startswith("Approval needed") for m in first_mail), [
        m["subject"] for m in first_mail
    ]
    # Repeat at the configured frequency: 1 minute, backdate, scan → occurrence 2 for both.
    await _set_policy(
        client, "access_request_approval_pending", repeat_every=1, repeat_unit="minutes"
    )
    await _backdate_states()
    scan = await client.post("/api/notifications/scan")
    assert scan.status_code == 200, scan.text
    assert scan.json()["sent"] >= 2, scan.text
    after = await _request_states(client, request_id, "access_request_approval_pending")
    assert {row["occurrence"] for row in after} == {2}, after
    idle = await client.post("/api/notifications/scan")
    assert idle.json()["sent"] == 0, idle.text  # idempotent inside the interval
    reminders = [
        m
        for m in await _messages(client, reference_id=str(request_id))
        if "Reminder" in m["subject"]
    ]
    assert len(reminders) == 2, reminders
    detail = (await client.get(f"/api/email/messages/{reminders[0]['id']}")).json()
    assert "/approvals" in detail["body_text"] or "/my-requests/" in detail["body_text"]
    # Alice decides → her reminder state closes; Cara's stays open.
    await _logout(client)
    await _login(client, "alice", PASSWORD)
    decided = await _decide(client, request_id, _row(request, "manager")["id"], "approved")
    assert decided.status_code == 200, decided.text
    await _as_admin(client)
    remaining = await _request_states(client, request_id, "access_request_approval_pending")
    assert [row["recipient_username"] for row in remaining] == ["cara"], remaining
    async with app_db.SessionLocal() as db:
        rows = (
            (
                await db.execute(
                    select(ReminderState).where(
                        ReminderState.event_key == "access_request_approval_pending",
                        ReminderState.reference_id == request_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        admin_id = (await client.get("/api/auth/me")).json()["id"]
        alice_row = next(row for row in rows if row.recipient_user_id != admin_id)
        assert alice_row.closed_at is not None
    # Cara approves → approved; the approved outcome goes to the recipient/requester once.
    await _logout(client)
    await _login(client, "cara", PASSWORD)
    finished = await _decide(client, request_id, _row(request, "source_owner")["id"], "approved")
    assert finished.status_code == 200, finished.text
    assert finished.json()["status"] == "approved"
    await _as_admin(client)
    assert await _request_states(client, request_id, "access_request_approval_pending") == []
    approved_mail = [
        m
        for m in await _messages(client, reference_id=str(request_id))
        if m["subject"].startswith("Approved")
    ]
    assert len(approved_mail) == 1, approved_mail


async def test_outcome_mail_dedupe_and_inbox_link(client: AsyncClient):
    seed = await _seed(client)
    await _logout(client)
    await _login(client, "alice", PASSWORD)
    # Alice is the requester and the recipient: one outcome mail, not two.
    request = (await _submit(client, seed["sales"]["id"])).json()
    assert request["status"] == "pending"
    cancelled = await client.post(
        f"/api/requests/{request['id']}/cancel", json={"reason": "No longer needed"}
    )
    assert cancelled.status_code == 200, cancelled.text
    inbox = (await client.get("/api/notifications/inbox?unread_only=false")).json()
    kinds = [n["kind"] for n in inbox["items"] if n["reference_id"] == str(request["id"])]
    assert kinds.count("request_cancelled") == 1, inbox
    link = next(n["link"] for n in inbox["items"] if n["kind"] == "request_cancelled")
    assert link.endswith(f"/my-requests/{request['id']}")
    await _as_admin(client)
    cancelled_mail = [
        m
        for m in await _messages(client, reference_id=str(request["id"]))
        if m["subject"].startswith("Cancelled")
    ]
    assert len(cancelled_mail) == 1, cancelled_mail


async def test_fulfilment_notice_repeats_and_closes_on_done(client: AsyncClient):
    seed = await _seed(client)
    cara = await _identity(client, "Cara")
    await _set_routing(client, default_technician_identity_id=cara["id"])
    await _owner_source(client, seed["source"]["id"], "Cara")
    await _logout(client)
    await _login(client, "bob", PASSWORD)
    request = (await _submit(client, seed["sales"]["id"])).json()
    body = await _approve_all(client, request, {"manager": "alice", "source_owner": "cara"})
    assert body["status"] == "approved"
    task_id = int(body["fulfilment_task_id"])
    await _as_admin(client)
    states = await _request_states(
        client, task_id, "access_request_fulfilment_pending", kind="remediation_task"
    )
    assert [row["recipient_username"] for row in states] == ["cara"], states
    grant_mail = [m for m in await _messages(client, reference_id=str(task_id))]
    assert any("Sales team" in m["subject"] for m in grant_mail), grant_mail
    # A repeat goes out when due.
    await _backdate_states()
    scan = await client.post("/api/notifications/scan")
    assert scan.status_code == 200, scan.text
    assert scan.json()["sent"] >= 1, scan.text
    repeated = await _request_states(
        client, task_id, "access_request_fulfilment_pending", kind="remediation_task"
    )
    assert repeated[0]["occurrence"] == 2, repeated
    # Cara marks it done → the state closes and the fulfilled outcome is sent.
    await _logout(client)
    await _login(client, "cara", PASSWORD)
    done = await client.post(
        f"/api/remediation/{task_id}/done", json={"note": "Added to the group"}
    )
    assert done.status_code == 200, done.text
    assert (await client.get(f"/api/requests/{request['id']}")).json()["status"] == "fulfilled"
    await _as_admin(client)
    assert (
        await _request_states(
            client, task_id, "access_request_fulfilment_pending", kind="remediation_task"
        )
        == []
    )
    fulfilled_mail = [
        m
        for m in await _messages(client, reference_id=str(request["id"]))
        if m["subject"].startswith("Granted")
    ]
    assert len(fulfilled_mail) == 1, fulfilled_mail


async def test_locked_row_sends_no_mail_to_the_locked_assignee(client: AsyncClient):
    seed = await _seed(client)
    # Dave has no manager and owns the source: his request locks on "source_owner" (self).
    await _owner_source(client, seed["source"]["id"], "Dave")
    await _logout(client)
    await _login(client, "dave", PASSWORD)
    request = (await _submit(client, seed["sales"]["id"])).json()
    assert request["status"] == "pending_override"
    await _as_admin(client)
    # No approval reminder at all: the only row is locked, and the locked person never hears
    # about their own approval. The administrators get the override request instead.
    assert await _request_states(client, request["id"], "access_request_approval_pending") == []
    states = await _states(client, event_key="self_approval_override_pending")
    assert [row["recipient_username"] for row in states] == ["admin"], states
    subjects = [m["subject"] for m in await _messages(client)]
    assert len(subjects) == 1 and "override" in subjects[0].lower(), subjects


async def test_locked_row_can_be_reassigned_then_decided(client: AsyncClient):
    seed = await _seed(client)
    await _owner_source(client, seed["source"]["id"], "Dave")
    await _logout(client)
    await _login(client, "dave", PASSWORD)
    request = (await _submit(client, seed["sales"]["id"])).json()
    assert request["status"] == "pending_override"
    locked = next(a for a in request["approvals"] if a["status"] == "locked")
    refused = await _decide(client, request["id"], locked["id"], "approved")
    assert refused.status_code == 403, refused.text
    # An administrator reassigns the locked row to Cara: the conflict is gone, no override needed.
    await _as_admin(client)
    moved = await client.post(
        f"/api/requests/{request['id']}/reassign",
        json={
            "approval_id": locked["id"],
            "target_role": "other",
            "target_identity_id": seed["ids"]["cara"]["id"],
            "reason": "Dave owns the source; Cara covers",
        },
    )
    assert moved.status_code == 200, moved.text
    body = moved.json()
    row = next(a for a in body["approvals"] if a["id"] == locked["id"])
    assert row["status"] == "pending"
    assert row["assignee_name"] == "Cara"
    assert row["reassigned_from_identity_id"] == seed["ids"]["dave"]["id"]
    # The pending override is superseded (closed with a note), not left for an administrator.
    decided = (await client.get("/api/overrides?status=rejected&limit=200")).json()["items"]
    superseded = next(o for o in decided if o["reference_id"] == locked["id"])
    assert superseded["decision_note"].startswith("Superseded: the approval was reassigned to Cara")
    pending = (await client.get("/api/overrides?status=pending&limit=200")).json()["items"]
    assert pending == [], pending
    await _logout(client)
    await _login(client, "cara", PASSWORD)
    decided = await _decide(client, request["id"], locked["id"], "approved")
    assert decided.status_code == 200, decided.text


async def test_grant_task_falls_back_to_administrators_without_technician(client: AsyncClient):
    seed = await _seed(client)
    await _owner_source(client, seed["source"]["id"], "Cara")
    await _logout(client)
    await _login(client, "bob", PASSWORD)
    request = (await _submit(client, seed["sales"]["id"])).json()
    body = await _approve_all(client, request, {"manager": "alice", "source_owner": "cara"})
    assert body["status"] == "approved"
    task = body["fulfilment_task"]
    assert task["assignee_identity_id"] is None
    assert task["status"] == "open"
    await _as_admin(client)
    states = await _request_states(
        client, task["id"], "access_request_fulfilment_pending", kind="remediation_task"
    )
    assert {row["recipient_username"] for row in states} == {"admin"}, states


async def test_recipient_cannot_close_own_grant_task(client: AsyncClient):
    seed = await _seed(client)
    cara = await _identity(client, "Cara")
    await _set_routing(client, default_technician_identity_id=cara["id"])
    await _owner_source(client, seed["source"]["id"], "Cara")
    await _logout(client)
    await _login(client, "bob", PASSWORD)
    request = (await _submit(client, seed["sales"]["id"])).json()
    body = await _approve_all(client, request, {"manager": "alice", "source_owner": "cara"})
    task_id = int(body["fulfilment_task_id"])
    # Bob is the recipient: refused with 403 even though he is not the assignee.
    await _logout(client)
    await _login(client, "bob", PASSWORD)
    refused = await client.post(
        f"/api/remediation/{task_id}/done", json={"note": "I did it myself"}
    )
    assert refused.status_code == 403, refused.text
    assert "yourself" in refused.json()["detail"]


async def test_partial_hold_is_not_detected_until_every_entitlement_is_held(client: AsyncClient):
    seed = await _seed(client)
    cara = await _identity(client, "Cara")
    await _set_routing(client, default_technician_identity_id=cara["id"])
    await _owner_source(client, seed["source"]["id"], "Cara")
    # A profile with two entitlements: sales + devs (Bob already holds devs).
    ents = {row["name"]: row["id"] for row in seed["entitlements"]}
    duo = await _profile(
        client, seed["source"]["id"], "Sales and dev", entitlement_ids=[ents["sales"], ents["devs"]]
    )
    await _logout(client)
    await _login(client, "bob", PASSWORD)
    request = (await _submit(client, duo["id"])).json()
    body = await _approve_all(client, request, {"manager": "alice", "source_owner": "cara"})
    assert body["status"] == "approved"
    # Bob holds one of two: re-uploading the same file runs the sync-end hook and leaves
    # the task open (partial hold).
    await _as_admin(client)
    reupload = await client.post(
        f"/api/sources/{seed['source']['id']}/upload",
        files={"file": ("employees.csv", EMPLOYEES.encode(), "text/csv")},
    )
    assert reupload.status_code == 202, reupload.text
    detail = (await client.get(f"/api/requests/{request['id']}")).json()
    assert detail["status"] == "approved", detail
    assert detail["fulfilment_task"]["status"] == "open"
    # A technician marks it done by hand → fulfilled.
    await _logout(client)
    await _login(client, "cara", PASSWORD)
    done = await client.post(
        f"/api/remediation/{detail['fulfilment_task_id']}/done", json={"note": "Granted"}
    )
    assert done.status_code == 200, done.text
    assert (await client.get(f"/api/requests/{request['id']}")).json()["status"] == "fulfilled"


async def test_detected_grant_is_verified_as_granted_not_removed(client: AsyncClient):
    seed = await _seed(client)
    await _owner_source(client, seed["source"]["id"], "Cara")
    await _logout(client)
    await _login(client, "bob", PASSWORD)
    request = (await _submit(client, seed["sales"]["id"])).json()
    body = await _approve_all(client, request, {"manager": "alice", "source_owner": "cara"})
    assert body["status"] == "approved"
    # Bob does not hold sales: the same upload leaves the grant task open.
    await _as_admin(client)
    reupload = await client.post(
        f"/api/sources/{seed['source']['id']}/upload",
        files={"file": ("employees.csv", EMPLOYEES.encode(), "text/csv")},
    )
    assert reupload.status_code == 202, reupload.text
    detail = (await client.get(f"/api/requests/{request['id']}")).json()
    assert detail["status"] == "approved", detail
    assert detail["fulfilment_task"]["status"] == "open"
    assert detail["fulfilment_task"]["verification"] == "pending"
    # Give Bob the group and re-sync: the task is detected and verified as *granted*.
    header, *rows = EMPLOYEES.splitlines()
    for index, row in enumerate(rows):
        if "bob@example.com" in row:
            rows[index] = row.rstrip() + ";sales"
    await client.post(
        f"/api/sources/{seed['source']['id']}/upload",
        files={"file": ("employees.csv", ("\n".join([header, *rows]) + "\n").encode(), "text/csv")},
    )
    detail = (await client.get(f"/api/requests/{request['id']}")).json()
    assert detail["status"] == "fulfilled", detail
    assert detail["fulfilment_task"]["status"] == "detected"
    assert detail["fulfilment_task"]["verification"] == "granted", detail["fulfilment_task"]


async def test_duplicate_submit_is_refused_and_audit_chain_verifies(client: AsyncClient):
    seed = await _seed(client)
    await _logout(client)
    await _login(client, "bob", PASSWORD)
    first = await _submit(client, seed["sales"]["id"])
    assert first.status_code == 201, first.text
    again = await _submit(client, seed["sales"]["id"])
    assert again.status_code == 409, again.text
    await _as_admin(client)
    verify = await client.get("/api/audit/verify")
    assert verify.status_code == 200 and verify.json()["ok"] is True, verify.text


async def test_concurrent_decisions_only_one_wins(client: AsyncClient):
    seed = await _seed(client)
    await _owner_source(client, seed["source"]["id"], "Cara")
    await _logout(client)
    await _login(client, "bob", PASSWORD)
    request = (await _submit(client, seed["sales"]["id"])).json()
    approval = _row(request, "manager")
    # Two sessions decide the same row at once: exactly one 200, the other 409.
    async with (
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as alice_a,
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as alice_b,
    ):
        await _login(alice_a, "alice", PASSWORD)
        await _login(alice_b, "alice", PASSWORD)
        results = await asyncio.gather(
            _decide(alice_a, request["id"], approval["id"], "approved"),
            _decide(alice_b, request["id"], approval["id"], "approved"),
        )
    codes = sorted(r.status_code for r in results)
    assert codes == [200, 409], [(r.status_code, r.text) for r in results]


async def test_profile_reminder_override_sets_the_schedule(client: AsyncClient):
    seed = await _seed(client)
    slow = await _profile(
        client,
        seed["source"]["id"],
        "Slow reminders",
        entitlement_ids=[{row["name"]: row["id"] for row in seed["entitlements"]}["sales"]],
        reminder_policy={"repeat_every": 3, "repeat_unit": "days"},
    )
    await _owner_source(client, seed["source"]["id"], "Cara")
    await _logout(client)
    await _login(client, "bob", PASSWORD)
    request = (await _submit(client, slow["id"])).json()
    await _as_admin(client)
    states = await _request_states(client, request["id"], "access_request_approval_pending")
    assert len(states) == 2, states
    # The policy says every 2 days; the profile says every 3 — the state follows the profile.
    now = datetime.now(UTC)
    for row in states:
        due = datetime.fromisoformat(row["next_due_at"]).replace(tzinfo=UTC)
        assert timedelta(days=2, hours=12) < due - now <= timedelta(days=3), (row, due - now)
    # A reminder rendered after the interval names the profile's interval: a second profile
    # with a 1-minute override is backdated and scanned, and its reminder says so.
    quick = await _profile(
        client,
        seed["source"]["id"],
        "Quick reminders",
        entitlement_ids=[{row["name"]: row["id"] for row in seed["entitlements"]}["admins"]],
        reminder_policy={"repeat_every": 1, "repeat_unit": "minutes"},
    )
    await _logout(client)
    await _login(client, "bob", PASSWORD)
    submitted = await _submit(client, quick["id"])
    assert submitted.status_code == 201, submitted.text
    second = submitted.json()
    await _as_admin(client)
    await _backdate_states(reference_id=second["id"])
    scan = await client.post("/api/notifications/scan")
    assert scan.json()["sent"] == 2, scan.text

    reminders = {
        m["id"]: m
        for m in await _messages(client, reference_id=second["id"])
        if "Reminder" in m["subject"]
    }
    assert len(reminders) == 2, [m["subject"] for m in await _messages(client)]
    body = (await client.get(f"/api/email/messages/{next(iter(reminders.values()))['id']}")).json()[
        "body_text"
    ]
    assert "every 1 minutes" in body or "every 1 minute" in body, body
    # The slow profile's requests were not reminded: their override interval has not passed.
    assert not [
        m for m in await _messages(client, reference_id=request["id"]) if "Reminder" in m["subject"]
    ], [m["subject"] for m in await _messages(client)]
