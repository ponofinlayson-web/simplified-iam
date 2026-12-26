"""Phase H run 2: access requests — submit, route, decide, override, reassign, cancel, fulfil."""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.asyncio

# Alice manages Bob and Cara; Dave has no manager (so a request for him locks on "manager").
EMPLOYEES = (
    "id,name,email,manager,department,groups\n"
    "1,Alice,alice@example.com,,Engineering,admins\n"
    "2,Bob,bob@example.com,Alice,Sales,devs\n"
    "3,Cara,carol@example.com,Alice,Sales,sales\n"
    "4,Dave,dave@example.com,,Sales,devs\n"
)
PASSWORD = "pw-for-tests"


async def _login(ac: AsyncClient, username: str = "admin", password: str = "admin-password"):
    response = await ac.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text


async def _logout(ac: AsyncClient) -> None:
    response = await ac.post("/api/auth/logout")
    assert response.status_code in (200, 204), response.text


async def _make_user(
    ac: AsyncClient, username: str, role: str, identity_id: int | None = None
) -> int:
    response = await ac.post(
        "/api/users",
        json={
            "username": username,
            "email": f"{username}@example.com",
            "password": PASSWORD,
            "role": role,
            "identity_id": identity_id,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _identities(ac: AsyncClient) -> list[dict[str, Any]]:
    return (await ac.get("/api/identities?limit=200")).json()["items"]


async def _identity(ac: AsyncClient, name: str) -> dict[str, Any]:
    for row in await _identities(ac):
        if row["display_name"] == name or row["username"] == name:
            return row
    raise AssertionError(f"{name} not found")


async def _profile(
    ac: AsyncClient,
    source_id: int,
    name: str,
    *,
    entitlement_ids: list[int] | None = None,
    owner_identity_id: int | None = None,
    approval_route: list[str] | None = None,
    requestable: bool = True,
    route_other_identity_id: int | None = None,
    reminder_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": name,
        "source_id": source_id,
        "owner_identity_id": owner_identity_id,
        "entitlement_ids": entitlement_ids or [],
        "requestable": requestable,
    }
    if approval_route is not None:
        payload["approval_route"] = approval_route
    if route_other_identity_id is not None:
        payload["route_other_identity_id"] = route_other_identity_id
    if reminder_policy is not None:
        payload["reminder_policy"] = reminder_policy
    response = await ac.post("/api/access-profiles", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _entitlements(ac: AsyncClient, source_id: int) -> list[dict[str, Any]]:
    rows = (await ac.get(f"/api/entitlements?source_id={source_id}&limit=200")).json()
    return rows["items"] if isinstance(rows, dict) else rows


async def _seed(client: AsyncClient) -> dict[str, Any]:
    """Authoritative feed, two profiles on it, and users linked to Alice / Bob / Cara / Dave."""
    await _login(client)
    created = await client.post(
        "/api/sources",
        json={
            "name": "Employees",
            "source_type": "delimited_file",
            "is_authoritative": True,
            "connector_config": {
                "delimiter": ",",
                "has_header": True,
                "multi_value_sep": ";",
                "columns": ["id", "name", "email", "manager", "department", "groups"],
                "mapping": {
                    "native_id": "id",
                    "account_name": "name",
                    "display_name": "name",
                    "email": "email",
                    "manager": "manager",
                    "department": "department",
                    "entitlements": ["groups"],
                },
            },
            "correlation_config": [{"account_attr": "email", "identity_attr": "email"}],
        },
    )
    assert created.status_code == 201, created.text
    source = created.json()
    uploaded = await client.post(
        f"/api/sources/{source['id']}/upload",
        files={"file": ("employees.csv", EMPLOYEES.encode(), "text/csv")},
    )
    assert uploaded.status_code == 202, uploaded.text
    ents = await _entitlements(client, source["id"])
    by_name = {row["name"]: row["id"] for row in ents}
    profiles = {
        "devs": await _profile(
            client, source["id"], "Developers", entitlement_ids=[by_name["devs"]]
        ),
        "sales": await _profile(
            client, source["id"], "Sales team", entitlement_ids=[by_name["sales"]]
        ),
    }
    identities: dict[str, dict[str, Any]] = {}
    for name, username in (("Alice", "alice"), ("Bob", "bob"), ("Cara", "cara"), ("Dave", "dave")):
        row = await _identity(client, name)
        identities[name.lower()] = row
        await _make_user(client, username, "reviewer", row["id"])
    return {"source": source, "entitlements": ents, "ids": identities, **profiles}


async def _submit(ac: AsyncClient, profile_id: int, **overrides: Any):
    payload = {"access_profile_id": profile_id, "justification": "Need it for the project"}
    payload.update(overrides)
    return await ac.post("/api/requests", json=payload)


async def _decide(
    ac: AsyncClient,
    request_id: int,
    approval_id: int,
    decision: str,
    comment: str | None = None,
):
    return await ac.post(
        f"/api/requests/{request_id}/decide",
        json={"approval_id": approval_id, "decision": decision, "comment": comment},
    )


def _row(detail: dict[str, Any], role: str) -> dict[str, Any]:
    return next(a for a in detail["approvals"] if a["role"] == role)


# --------------------------------------------------------------------------------------------
# 1. Submit validations (the ordered sentence pipeline)
# -------------------------------------------------------------------------------------------


async def test_submit_pipeline_and_manager_queue(client: AsyncClient):
    seed = await _seed(client)
    await client.put(
        f"/api/sources/{seed['source']['id']}",
        json={"owner_identity_id": seed["ids"]["cara"]["id"]},
    )
    await _logout(client)
    await _login(client, "bob", PASSWORD)
    unknown = await _submit(client, 99999)
    assert unknown.status_code == 404, unknown.text
    # Bob already holds "devs" → 409 already_has_access.
    already = await _submit(client, seed["devs"]["id"])
    assert already.status_code == 409, already.text
    assert "already holds" in already.json()["detail"]
    created = await _submit(client, seed["sales"]["id"])
    assert created.status_code == 201, created.text
    detail = created.json()
    assert detail["status"] == "pending"
    assert {a["role"] for a in detail["approvals"]} == {"manager", "source_owner"}
    assert {a["status"] for a in detail["approvals"]} == {"pending"}
    assert _row(detail, "manager")["assignee_name"] == "Alice"
    assert _row(detail, "source_owner")["assignee_name"] == "Cara"
    # One open request per (identity, profile).
    duplicate = await _submit(client, seed["sales"]["id"])
    assert duplicate.status_code == 409, duplicate.text
    assert "already exists" in duplicate.json()["detail"]
    # Alice (manager) sees exactly one card in her queue.
    await _logout(client)
    await _login(client, "alice", PASSWORD)
    queue = await client.get("/api/requests/approvals/pending")
    assert queue.status_code == 200, queue.text
    assert queue.json()["total"] == 1, queue.text
    card = queue.json()["items"][0]
    assert card["profile_name"] == "Sales team"
    assert card["identity_name"] == "Bob"
    assert card["role"] == "manager"
    assert card["status"] == "pending"
    count = await client.get("/api/requests/approvals/pending?count_only=true")
    assert count.json() == {"items": [], "total": 1}


async def test_submit_requires_identity_link(client: AsyncClient):
    await _seed(client)
    await _make_user(client, "nobody", "reviewer")
    await _logout(client)
    await _login(client, "nobody", PASSWORD)
    response = await _submit(client, 1)
    assert response.status_code == 400, response.text
    assert "not linked to an identity" in response.json()["detail"]


async def test_auditor_is_read_only_on_requests(client: AsyncClient):
    """SPEC roles table: an auditor watches requests but never submits or decides one."""
    seed = await _seed(client)
    await _make_user(client, "watcher", "auditor", identity_id=1)
    await _logout(client)
    await _login(client, "bob", PASSWORD)
    created = await _submit(client, seed["sales"]["id"])
    assert created.status_code == 201, created.text
    request_id = created.json()["id"]
    await _logout(client)
    await _login(client, "watcher", PASSWORD)
    assert (await _submit(client, seed["sales"]["id"])).status_code == 403
    assert (
        await client.post(f"/api/requests/{request_id}/comments", json={"body": "x"})
    ).status_code == 403
    assert (await client.post(f"/api/requests/{request_id}/cancel", json={})).status_code == 403
    assert (
        await client.post(
            f"/api/requests/{request_id}/decide",
            json={"approval_id": 1, "decision": "approved"},
        )
    ).status_code == 403
    # …while the read surface stays open to the auditor.
    assert (await client.get("/api/requests")).status_code == 200
    assert (await client.get(f"/api/requests/{request_id}")).status_code == 200
    assert (await client.get("/api/requests/export.csv")).status_code == 200


async def test_nested_decide_and_reassign_paths_and_nobody_target(client: AsyncClient):
    """The brief's nested ``/approvals/{approval_id}/decide|reassign`` paths, and a role nobody
    matches → 400."""
    seed = await _seed(client)
    await client.put(
        f"/api/sources/{seed['source']['id']}",
        json={"owner_identity_id": seed["ids"]["cara"]["id"]},
    )
    await _logout(client)
    await _login(client, "bob", PASSWORD)
    created = await _submit(client, seed["sales"]["id"])
    assert created.status_code == 201, created.text
    detail = created.json()
    request_id = detail["id"]
    manager_row = _row(detail, "manager")
    await _logout(client)
    await _login(client, "alice", PASSWORD)
    # Nested reassign path: Alice (manager, assignee) moves her row to the source owner Cara.
    moved = await client.post(
        f"/api/requests/{request_id}/approvals/{manager_row['id']}/reassign",
        json={"target_role": "source_owner", "reason": "please"},
    )
    assert moved.status_code == 200, moved.text
    owner_row = _row(moved.json(), "source_owner")
    assert owner_row["assignee_name"] == "Cara"
    # With no source owner, no source technician and no default technician, 'technician'
    # resolves to nobody, and the admin fallback is not a valid reassign target.
    await _logout(client)
    await _login(client)  # admin
    await client.put(
        f"/api/sources/{seed['source']['id']}",
        json={"owner_identity_id": None, "technician_identity_id": None},
    )
    await client.put("/api/settings/routing", json={"default_technician_identity_id": None})
    nobody = await client.post(
        f"/api/requests/{request_id}/approvals/{owner_row['id']}/reassign",
        json={"target_role": "technician", "reason": "nobody"},
    )
    assert nobody.status_code == 400, nobody.text
    assert "Nobody matches" in nobody.json()["detail"]
    # Nested decide path: admin approves every pending row; the request completes.
    for pending in [
        a
        for a in (await client.get(f"/api/requests/{request_id}")).json()["approvals"]
        if a["status"] == "pending"
    ]:
        decided = await client.post(
            f"/api/requests/{request_id}/approvals/{pending['id']}/decide",
            json={"decision": "approved", "comment": "ok"},
        )
        assert decided.status_code == 200, decided.text
    assert decided.json()["status"] == "approved"


async def test_submit_refuses_inactive_or_unrequestable_profile(client: AsyncClient):
    seed = await _seed(client)
    response = await client.put(
        f"/api/access-profiles/{seed['devs']['id']}", json={"is_active": False}
    )
    assert response.status_code == 200, response.text
    response = await client.put(
        f"/api/access-profiles/{seed['sales']['id']}", json={"requestable": False}
    )
    assert response.status_code == 200, response.text
    await _logout(client)
    await _login(client, "bob", PASSWORD)
    inactive = await _submit(client, seed["devs"]["id"])
    assert inactive.status_code == 400, inactive.text
    assert "Inactive" in inactive.json()["detail"]
    unrequestable = await _submit(client, seed["sales"]["id"])
    assert unrequestable.status_code == 400, unrequestable.text
    assert "not requestable" in unrequestable.json()["detail"]


async def test_submit_refuses_inactive_recipient(client: AsyncClient):
    seed = await _seed(client)
    # Deactivate Bob directly (the identities API has no is_active toggle).
    from sqlalchemy import update

    import app.db as db_module
    from app.models.identity import Identity as IdentityModel

    async with db_module.SessionLocal() as session:
        await session.execute(
            update(IdentityModel)
            .where(IdentityModel.id == seed["ids"]["bob"]["id"])
            .values(is_active=False)
        )
        await session.commit()
    # Bob logs in and requests for himself → the recipient is not active.
    await _logout(client)
    await _login(client, "bob", PASSWORD)
    response = await _submit(client, seed["sales"]["id"])
    assert response.status_code == 400, response.text
    assert "not an active identity" in response.json()["detail"]


async def test_on_behalf_rules(client: AsyncClient):
    seed = await _seed(client)
    await _logout(client)
    await _login(client, "alice", PASSWORD)
    ids = seed["ids"]
    # Alice manages Bob → allowed.
    allowed = await client.post(
        "/api/requests",
        json={"access_profile_id": seed["sales"]["id"], "identity_id": ids["bob"]["id"]},
    )
    assert allowed.status_code == 201, allowed.text
    assert allowed.json()["on_behalf"] is True
    # Dave does not report to Alice → 403.
    refused = await client.post(
        "/api/requests",
        json={"access_profile_id": seed["sales"]["id"], "identity_id": ids["dave"]["id"]},
    )
    assert refused.status_code == 403, refused.text
    assert "does not report to you" in refused.json()["detail"]
    # Cara reports to Alice but already holds "sales" → 409 already_has_access.
    holds = await client.post(
        "/api/requests",
        json={"access_profile_id": seed["sales"]["id"], "identity_id": ids["cara"]["id"]},
    )
    assert holds.status_code == 409, holds.text
    # Disable on-behalf (admin): now Alice can only request for herself.
    await _logout(client)
    await _login(client)
    settings = await client.put("/api/settings/routing", json={"allow_on_behalf": False})
    assert settings.status_code == 200, settings.text
    await _logout(client)
    await _login(client, "alice", PASSWORD)
    disabled = await client.post(
        "/api/requests",
        json={"access_profile_id": seed["devs"]["id"], "identity_id": ids["bob"]["id"]},
    )
    assert disabled.status_code == 403, disabled.text
    assert "disabled" in disabled.json()["detail"]
    # Self-request still allowed with on-behalf off.
    own = await _submit(client, seed["devs"]["id"])
    assert own.status_code == 201, own.text


async def test_self_approval_lock_and_override_flow(client: AsyncClient):
    seed = await _seed(client)
    # Alice is the source owner and requests "Sales team" for herself: the source_owner role
    # resolves to the recipient, so that row is locked and the request waits for an override.
    await client.put(
        f"/api/sources/{seed['source']['id']}",
        json={"owner_identity_id": seed["ids"]["alice"]["id"]},
    )
    await _logout(client)
    await _login(client, "alice", PASSWORD)
    created = await _submit(client, seed["sales"]["id"])
    assert created.status_code == 201, created.text
    detail = created.json()
    assert detail["status"] == "pending_override"
    locked = [a for a in detail["approvals"] if a["status"] == "locked"]
    assert len(locked) == 1, detail["approvals"]
    assert locked[0]["role"] == "source_owner"
    assert locked[0]["skip_reason"] == "self-approval: needs an override"
    # She cannot decide the locked row (403), but it stays visible in her queue so she
    # knows an administrator has to approve an override.
    refused = await _decide(client, detail["id"], locked[0]["id"], "approved")
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"].startswith("This approval is locked")
    queue = (await client.get("/api/requests/approvals/pending")).json()
    assert queue["total"] == 1, queue
    assert queue["items"][0]["status"] == "locked"
    assert queue["items"][0]["locked"] is True
    assert queue["items"][0]["lock_reason"] == "self-approval: needs an override"
    # An administrator approves the override.
    await _logout(client)
    await _login(client)
    pending = (await client.get("/api/overrides?status=pending&limit=200")).json()["items"]
    assert len(pending) == 1, pending
    override = pending[0]
    assert override["reference_type"] == "access_request_approval"
    # The admin's Overrides table links back to the request, not to an opaque approval id.
    assert override["access_request_id"] == detail["id"]
    assert override["reference_id"] == locked[0]["id"]
    decided = await client.post(
        f"/api/overrides/{override['id']}/decide", json={"approve": True, "note": "ok"}
    )
    assert decided.status_code == 200, decided.text
    # The requester's inbox sentence names the access profile and the request — never the
    # storage key ``access_request_approval`` nor the bare approval-row id.
    await _logout(client)
    await _login(client, "alice", PASSWORD)
    inbox = (await client.get("/api/notifications/inbox?unread_only=false")).json()
    note = next(row for row in inbox["items"] if row["kind"] == "self_approval_override_decided")
    assert note["title"] == "Override approved: you may now decide", note
    assert '"Sales team"' in note["body"] and f"request #{detail['id']}" in note["body"], note
    assert "access_request_approval" not in note["body"], note
    assert note["body"].endswith("Note: ok"), note
    await _logout(client)
    # The row is pending again, Alice may decide it, and the decision carries the override id.
    await _login(client, "alice", PASSWORD)
    detail = (await client.get(f"/api/requests/{detail['id']}")).json()
    owner_row = _row(detail, "source_owner")
    assert owner_row["status"] == "pending"
    approved = await _decide(client, detail["id"], owner_row["id"], "approved")
    assert approved.status_code == 200, approved.text
    assert _row(approved.json(), "source_owner")["override_id"] == override["id"]
    # The manager row (also Alice — she has no manager, so skipped) → request approved.
    assert approved.json()["status"] == "approved"
    assert approved.json()["fulfilment_task_id"] is not None


async def test_override_rejection_skips_row_and_administrator_takes_it(client: AsyncClient):
    seed = await _seed(client)
    await client.put(
        f"/api/sources/{seed['source']['id']}",
        json={"owner_identity_id": seed["ids"]["alice"]["id"]},
    )
    await _logout(client)
    await _login(client, "alice", PASSWORD)
    created = await _submit(client, seed["sales"]["id"])
    request_id = created.json()["id"]
    await _logout(client)
    await _login(client)
    override = (await client.get("/api/overrides?status=pending&limit=200")).json()["items"][0]
    decided = await client.post(
        f"/api/overrides/{override['id']}/decide", json={"approve": False, "note": "no"}
    )
    assert decided.status_code == 200, decided.text
    detail = (await client.get(f"/api/requests/{request_id}")).json()
    owner_row = _row(detail, "source_owner")
    assert owner_row["status"] == "skipped"
    assert owner_row["skip_reason"] == "self-approval denied"
    # fallback_to_admins appends an administrator row (assignee None = any administrator).
    admin_rows = [a for a in detail["approvals"] if a["role"] == "administrator"]
    assert len(admin_rows) == 1, detail["approvals"]
    assert admin_rows[0]["assignee_identity_id"] is None
    assert admin_rows[0]["status"] == "pending"


async def test_source_owner_decides_and_request_becomes_approved_with_grant_task(
    client: AsyncClient,
):
    seed = await _seed(client)
    # Cara owns the source, Alice manages Bob: two distinct parallel approvers.
    await client.put(
        f"/api/sources/{seed['source']['id']}",
        json={"owner_identity_id": seed["ids"]["cara"]["id"]},
    )
    await _logout(client)
    await _login(client, "bob", PASSWORD)
    created = await _submit(client, seed["sales"]["id"])
    assert created.status_code == 201, created.text
    detail = created.json()
    request_id = detail["id"]
    assert _row(detail, "manager")["assignee_identity_id"] == seed["ids"]["alice"]["id"]
    assert _row(detail, "source_owner")["assignee_identity_id"] == seed["ids"]["cara"]["id"]
    # A non-approver cannot decide (403).
    await _logout(client)
    await _login(client, "dave", PASSWORD)
    refused = await _decide(client, request_id, _row(detail, "manager")["id"], "approved")
    assert refused.status_code == 403, refused.text
    # The manager approves → still pending (owner row open).
    await _logout(client)
    await _login(client, "alice", PASSWORD)
    first = await _decide(client, request_id, _row(detail, "manager")["id"], "approved")
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "pending"
    # The owner approves → approved, with a grant task opened.
    await _logout(client)
    await _login(client, "cara", PASSWORD)
    second = await _decide(client, request_id, _row(detail, "source_owner")["id"], "approved")
    assert second.status_code == 200, second.text
    body = second.json()
    assert body["status"] == "approved"
    assert body["approved_at"] is not None
    assert body["fulfilment_task_id"] is not None
    assert body["fulfilment_task"]["kind"] == "grant"
    assert body["fulfilment_task"]["status"] == "open"
    checklist = body["fulfilment_checklist"]
    assert len(checklist) == 1
    assert checklist[0]["name"] == "sales"
    assert checklist[0]["id"] == next(e["id"] for e in seed["entitlements"] if e["name"] == "sales")
    assert checklist[0]["held"] is False
    assert checklist[0]["identity_name"] == "Bob"
    # A decided row cannot be decided again (409).
    again = await _decide(client, request_id, _row(detail, "source_owner")["id"], "approved")
    assert again.status_code == 409, again.text


async def test_rejection_requires_comment_and_rejects_the_request(client: AsyncClient):
    seed = await _seed(client)
    await client.put(
        f"/api/sources/{seed['source']['id']}",
        json={"owner_identity_id": seed["ids"]["cara"]["id"]},
    )
    await _logout(client)
    await _login(client, "bob", PASSWORD)
    detail = (await _submit(client, seed["sales"]["id"])).json()
    await _logout(client)
    await _login(client, "alice", PASSWORD)
    no_comment = await _decide(client, detail["id"], _row(detail, "manager")["id"], "rejected")
    assert no_comment.status_code == 400, no_comment.text
    rejected = await _decide(
        client, detail["id"], _row(detail, "manager")["id"], "rejected", "Not needed"
    )
    assert rejected.status_code == 200, rejected.text
    body = rejected.json()
    assert body["status"] == "rejected"
    # The other open rows are skipped with the reason.
    owner = _row(body, "source_owner")
    assert owner["status"] == "skipped"
    assert owner["skip_reason"] == "request rejected"
    # No grant task for a rejected request.
    assert body["fulfilment_task_id"] is None


async def test_open_request_cap(client: AsyncClient):
    seed = await _seed(client)
    # Lower the cap to 1 through the routing settings.
    response = await client.put("/api/settings/routing", json={"max_open_per_identity": 1})
    assert response.status_code == 200, response.text
    # Give Bob a second profile to request.
    ents = {row["name"]: row["id"] for row in seed["entitlements"]}
    third = await _profile(client, seed["source"]["id"], "Admins", entitlement_ids=[ents["admins"]])
    await _logout(client)
    await _login(client, "bob", PASSWORD)
    first = await _submit(client, seed["sales"]["id"])
    assert first.status_code == 201, first.text
    second = await _submit(client, third["id"])
    assert second.status_code == 400, second.text
    assert "open request" in second.json()["detail"]


async def test_justification_required_for_privileged_profile(client: AsyncClient):
    seed = await _seed(client)
    # Mark "sales" privileged at the entitlement level.
    sales = next(row for row in seed["entitlements"] if row["name"] == "sales")
    response = await client.put(f"/api/entitlements/{sales['id']}", json={"is_privileged": True})
    assert response.status_code == 200, response.text
    await _logout(client)
    await _login(client, "bob", PASSWORD)
    missing = await _submit(client, seed["sales"]["id"], justification="")
    assert missing.status_code == 400, missing.text
    assert "justification is required" in missing.json()["detail"]
    ok = await _submit(client, seed["sales"]["id"], justification="Auditor needs it")
    assert ok.status_code == 201, ok.text


async def test_reassign_never_to_recipient_or_requester(client: AsyncClient):
    seed = await _seed(client)
    await _logout(client)
    await _login(client, "bob", PASSWORD)
    detail = (await _submit(client, seed["sales"]["id"])).json()
    request_id = detail["id"]
    bob_id = seed["ids"]["bob"]["id"]
    cara_id = seed["ids"]["cara"]["id"]
    await _logout(client)
    await _login(client, "alice", PASSWORD)
    manager_row = _row(detail, "manager")
    # To the recipient (Bob) → 400.
    to_recipient = await client.post(
        f"/api/requests/{request_id}/reassign",
        json={
            "approval_id": manager_row["id"],
            "target_role": "other",
            "target_identity_id": bob_id,
            "reason": "wrong",
        },
    )
    assert to_recipient.status_code == 400, to_recipient.text
    assert "recipient" in to_recipient.json()["detail"].lower()
    # To the requester (Bob is both here) — use Cara, who is not an approver yet.
    to_other = await client.post(
        f"/api/requests/{request_id}/reassign",
        json={
            "approval_id": manager_row["id"],
            "target_role": "other",
            "target_identity_id": cara_id,
            "reason": "Cara covers for me",
        },
    )
    assert to_other.status_code == 200, to_other.text
    moved = _row(to_other.json(), "manager")
    assert moved["assignee_identity_id"] == cara_id
    assert moved["reassigned"] is True
    assert moved["reassigned_by"] == "alice"
    assert moved["reassignment_reason"] == "Cara covers for me"
    # Cara can now decide it.
    await _logout(client)
    await _login(client, "cara", PASSWORD)
    decided = await _decide(client, request_id, moved["id"], "approved")
    assert decided.status_code == 200, decided.text


async def test_cancel_by_requester_closes_rows_and_task(client: AsyncClient):
    seed = await _seed(client)
    await _logout(client)
    await _login(client, "bob", PASSWORD)
    detail = (await _submit(client, seed["sales"]["id"])).json()
    cancelled = await client.post(
        f"/api/requests/{detail['id']}/cancel", json={"comment": "No longer needed"}
    )
    assert cancelled.status_code == 200, cancelled.text
    body = cancelled.json()
    assert body["status"] == "cancelled"
    assert {a["status"] for a in body["approvals"]} == {"skipped"}
    assert all(a["skip_reason"] == "request cancelled" for a in body["approvals"])
    # A cancelled request cannot be decided.
    await _logout(client)
    await _login(client, "alice", PASSWORD)
    refused = await _decide(client, body["id"], _row(body, "manager")["id"], "approved")
    assert refused.status_code == 409, refused.text


async def test_admin_cancel_of_approved_request_cancels_grant_task(client: AsyncClient):
    seed = await _seed(client)
    # Alice manages Bob and owns the source: one deduped row decides it.
    response = await client.put(
        f"/api/sources/{seed['source']['id']}",
        json={"owner_identity_id": seed["ids"]["alice"]["id"]},
    )
    assert response.status_code == 200, response.text
    await _logout(client)
    await _login(client, "bob", PASSWORD)
    detail = (await _submit(client, seed["sales"]["id"])).json()
    await _logout(client)
    await _login(client, "alice", PASSWORD)
    manager_row = _row(detail, "manager")
    await _decide(client, detail["id"], manager_row["id"], "approved")
    await _logout(client)
    await _login(client)
    cancelled = await client.post(
        f"/api/requests/{detail['id']}/cancel", json={"comment": "Wrong request"}
    )
    assert cancelled.status_code == 200, cancelled.text
    body = cancelled.json()
    assert body["status"] == "cancelled"
    assert body["fulfilment_task"]["status"] == "cancelled"


async def test_comments_and_timeline(client: AsyncClient):
    seed = await _seed(client)
    await _logout(client)
    await _login(client, "bob", PASSWORD)
    detail = (await _submit(client, seed["sales"]["id"], comment="Please rush this")).json()
    assert [c["body"] for c in detail["comments"]] == ["Please rush this"]
    added = await client.post(
        f"/api/requests/{detail['id']}/comments", json={"body": "Approver note"}
    )
    assert added.status_code == 201, added.text
    assert [c["body"] for c in added.json()["comments"]] == ["Please rush this", "Approver note"]
    # The step bar reflects the status; comments are their own log.
    events = [e["event"] for e in added.json()["timeline"]]
    assert events == ["submitted"]


async def test_lists_stats_visibility_and_csv(client: AsyncClient):
    seed = await _seed(client)
    await client.put(
        f"/api/sources/{seed['source']['id']}",
        json={"owner_identity_id": seed["ids"]["alice"]["id"]},
    )
    await _logout(client)
    await _login(client, "bob", PASSWORD)
    mine = (await _submit(client, seed["sales"]["id"])).json()
    await _logout(client)
    await _login(client, "alice", PASSWORD)
    # Alice requests for herself → pending_override (she is the source owner = recipient).
    locked = (await _submit(client, seed["sales"]["id"])).json()
    assert locked["status"] == "pending_override"
    # Non-admin: only the requests they are in (Alice is in #2 only; Bob is in #1).
    mine_list = await client.get("/api/requests/mine")
    assert mine_list.status_code == 200, mine_list.text
    assert {row["id"] for row in mine_list.json()["items"]} == {locked["id"]}
    # A participant (assignee) may read it; a stranger gets 403.
    detail = await client.get(f"/api/requests/{locked['id']}")
    assert detail.status_code == 200, detail.text
    # Admin list + filters + stats + CSV.
    await _logout(client)
    await _login(client)
    every = await client.get("/api/requests")
    assert every.status_code == 200, every.text
    assert every.json()["total"] == 2
    only_locked = await client.get("/api/requests?status=pending_override")
    assert [row["id"] for row in only_locked.json()["items"]] == [locked["id"]]
    stats = await client.get("/api/requests/stats")
    assert stats.status_code == 200, stats.text
    assert stats.json()["open"] == 2
    assert stats.json()["pending_override"] == 1
    csv = await client.get("/api/requests/export.csv")
    assert csv.status_code == 200, csv.text
    lines = csv.text.strip().splitlines()
    assert lines[0].startswith("id,status,")
    assert len(lines) == 3
    assert "Sales team" in csv.text
    # A stranger cannot read a request they are not in (403).
    await _logout(client)
    await _login(client, "dave", PASSWORD)
    refused = await client.get(f"/api/requests/{mine['id']}")
    assert refused.status_code == 403, refused.text


async def test_reviewer_reads_scoped_profiles_and_identities(client: AsyncClient):
    """The request picker's reads work for a reviewer, scoped to what they may request."""
    seed = await _seed(client)
    hidden = await _profile(
        client,
        seed["source"]["id"],
        "Dormant",
        entitlement_ids=[seed["entitlements"][0]["id"]],
        requestable=False,
    )
    await _logout(client)
    await _login(client, "alice", PASSWORD)
    profiles = await client.get("/api/access-profiles")
    assert profiles.status_code == 200, profiles.text
    names = {row["name"] for row in profiles.json()}
    assert {"Developers", "Sales team"} <= names
    assert "Dormant" not in names
    # A single profile read stays available (the routing preview needs its route).
    one = await client.get(f"/api/access-profiles/{seed['sales']['id']}")
    assert one.status_code == 200, one.text
    dormant = await client.get(f"/api/access-profiles/{hidden['id']}")
    assert dormant.status_code == 403, dormant.text
    # Alice sees herself and her reports (Bob, Cara), never the unrelated Dave.
    listing = await client.get("/api/identities?limit=200")
    assert listing.status_code == 200, listing.text
    seen = {row["display_name"] for row in listing.json()["items"]}
    assert {"Alice", "Bob", "Cara"} <= seen and "Dave" not in seen, seen
    dave = seed["ids"]["dave"]
    stranger = await client.get(f"/api/identities/{dave['id']}")
    assert stranger.status_code == 403, stranger.text
    # "Own profile": Alice reads her own entitlements (the admins group) but never Dave's.
    own = await client.get(f"/api/identities/{seed['ids']['alice']['id']}/entitlements")
    assert own.status_code == 200 and {row["name"] for row in own.json()} == {"admins"}, own.text
    foreign = await client.get(f"/api/identities/{dave['id']}/entitlements")
    assert foreign.status_code == 403, foreign.text
    # Admin still sees everything, including the non-requestable profile.
    await _logout(client)
    await _login(client)
    assert {row["name"] for row in (await client.get("/api/access-profiles")).json()} >= {
        "Developers",
        "Sales team",
        "Dormant",
    }
    assert (await client.get("/api/identities?limit=200")).json()["total"] == 4
    assert (await client.get(f"/api/identities/{dave['id']}")).status_code == 200
    assert hidden["requestable"] is False


async def test_routing_preview_shows_every_role(client: AsyncClient):
    seed = await _seed(client)
    await client.put(
        f"/api/sources/{seed['source']['id']}",
        json={"owner_identity_id": seed["ids"]["cara"]["id"]},
    )
    bob_id = seed["ids"]["bob"]["id"]
    preview = await client.get(
        f"/api/requests/routing?access_profile_id={seed['sales']['id']}&identity_id={bob_id}"
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["roles"] == ["manager", "source_owner"]
    assert [s["role"] for s in body["steps"]] == ["manager", "source_owner"]
    assert body["needs_override"] is False
    assert "Alice" in body["sentence"]


async def test_profile_route_settings_validation(client: AsyncClient):
    seed = await _seed(client)
    # Unknown role → 422; "other" without identity → 400.
    bad = await client.post(
        "/api/access-profiles",
        json={
            "name": "Bad route",
            "source_id": seed["source"]["id"],
            "approval_route": ["manager", "wizard"],
        },
    )
    assert bad.status_code == 422, bad.text
    other = await client.post(
        "/api/access-profiles",
        json={
            "name": "Other route",
            "source_id": seed["source"]["id"],
            "approval_route": ["other"],
        },
    )
    assert other.status_code == 400, other.text
    alice = await _identity(client, "Alice")
    good = await client.post(
        "/api/access-profiles",
        json={
            "name": "Other route",
            "source_id": seed["source"]["id"],
            "approval_route": ["other"],
            "route_other_identity_id": alice["id"],
        },
    )
    assert good.status_code == 201, good.text
    assert good.json()["approval_route"] == ["other"]
    assert good.json()["route_other_identity_id"] == alice["id"]


async def test_empty_route_refused_for_privileged_profile(client: AsyncClient):
    seed = await _seed(client)
    sales = next(row for row in seed["entitlements"] if row["name"] == "sales")
    response = await client.put(f"/api/entitlements/{sales['id']}", json={"is_privileged": True})
    assert response.status_code == 200, response.text
    refused = await client.post(
        "/api/access-profiles",
        json={
            "name": "Privileged no approver",
            "source_id": seed["source"]["id"],
            "entitlement_ids": [sales["id"]],
            "approval_route": [],
        },
    )
    assert refused.status_code == 400, refused.text
    assert "needs an approver" in refused.json()["detail"]


async def test_source_owner_and_technician_can_be_cleared_and_route_falls_back(client: AsyncClient):
    seed = await _seed(client)
    source_id = seed["source"]["id"]
    cara = await _identity(client, "Cara")
    # Set, then clear with an explicit null: the UI's "None" option sends exactly this.
    set_both = await client.put(
        f"/api/sources/{source_id}",
        json={"owner_identity_id": cara["id"], "technician_identity_id": cara["id"]},
    )
    assert set_both.status_code == 200
    assert set_both.json()["owner_identity_id"] == cara["id"]
    cleared = await client.put(
        f"/api/sources/{source_id}",
        json={"owner_identity_id": None, "technician_identity_id": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["owner_identity_id"] is None, cleared.text
    assert cleared.json()["technician_identity_id"] is None, cleared.text
    # A payload that leaves the fields out keeps the stored value (partial update semantics).
    await client.put(f"/api/sources/{source_id}", json={"owner_identity_id": cara["id"]})
    renamed = await client.put(f"/api/sources/{source_id}", json={"name": "Renamed again"})
    assert renamed.status_code == 200 and renamed.json()["owner_identity_id"] == cara["id"]
    # The owner role now resolves to nobody → the administrator fallback row.
    await client.put(f"/api/sources/{source_id}", json={"owner_identity_id": None})
    owner_only = await _profile(
        client,
        source_id,
        "Owner only",
        entitlement_ids=[seed["sales"]["id"]],
        approval_route=["source_owner"],
    )
    bob = await _identity(client, "Bob")
    preview = await client.get(
        "/api/requests/routing",
        params={"access_profile_id": owner_only["id"], "identity_id": bob["id"]},
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["admin_fallback"] is True, body
    assert [step["role"] for step in body["steps"]] == ["administrator"], body
    assert body["skipped"] == [{"role": "source_owner", "reason": "no source owner"}], body


async def test_fulfilment_done_and_detected_by_sync(client: AsyncClient):
    seed = await _seed(client)
    # Cara owns the source so the owner row is distinct from the manager (Alice).
    await client.put(
        f"/api/sources/{seed['source']['id']}",
        json={"owner_identity_id": seed["ids"]["cara"]["id"]},
    )
    await _logout(client)
    await _login(client, "bob", PASSWORD)
    detail = (await _submit(client, seed["sales"]["id"])).json()
    await _logout(client)
    await _login(client, "alice", PASSWORD)
    await _decide(client, detail["id"], _row(detail, "manager")["id"], "approved")
    await _logout(client)
    await _login(client, "cara", PASSWORD)
    await _decide(client, detail["id"], _row(detail, "source_owner")["id"], "approved")
    approved = (await client.get(f"/api/requests/{detail['id']}")).json()
    assert approved["status"] == "approved"
    task_id = approved["fulfilment_task_id"]
    # The technician / administrator marks the task done → the request is fulfilled.
    task = (await client.get(f"/api/remediation/{task_id}")).json()
    assert task["kind"] == "grant"
    assert task["access_request_id"] == detail["id"]
    await _logout(client)
    await _login(client)
    done = await client.post(
        f"/api/remediation/{task_id}/done", json={"note": "Granted in the directory"}
    )
    assert done.status_code == 200, done.text
    fulfilled = (await client.get(f"/api/requests/{detail['id']}")).json()
    assert fulfilled["status"] == "fulfilled"
    assert fulfilled["closed_at"] is not None
    assert [e["event"] for e in fulfilled["timeline"]] == [
        "submitted",
        "approved",
        "granted",
        "fulfilled",
    ]
    # A fulfilled request cannot be cancelled (409).
    refused = await client.post(f"/api/requests/{detail['id']}/cancel", json={})
    assert refused.status_code == 409, refused.text
