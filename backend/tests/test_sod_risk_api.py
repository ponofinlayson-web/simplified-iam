"""Phase I: SoD / risk API routes, RBAC, contracts and CSV exports."""

from __future__ import annotations

from httpx import AsyncClient

EMPLOYEES = (
    "id,name,email,manager,department,groups\n"
    "1,Alice,alice@example.com,,Engineering,admins\n"
    "2,Bob,bob@example.com,Alice,Sales,devs\n"
    "3,Cara,carol@example.com,Alice,Sales,sales\n"
)

PASSWORD = "pw-for-tests"


async def _login(ac: AsyncClient, username: str = "admin", password: str = "admin-password"):
    response = await ac.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text


async def _logout(ac: AsyncClient) -> None:
    await ac.post("/api/auth/logout")


async def _make_user(ac: AsyncClient, username: str, role: str, identity_id: int) -> None:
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


async def _seed_source(ac: AsyncClient) -> dict:
    created = await ac.post(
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
    uploaded = await ac.post(
        f"/api/sources/{source['id']}/upload",
        files={"file": ("employees.csv", EMPLOYEES.encode(), "text/csv")},
    )
    assert uploaded.status_code == 202, uploaded.text
    return source


async def _identity_id(ac: AsyncClient, email: str) -> int:
    rows = (await ac.get("/api/identities?limit=200")).json()["items"]
    for row in rows:
        if row["email"] == email:
            return row["id"]
    raise AssertionError(f"{email} not found")


async def _entitlement(ac: AsyncClient, source_id: int, name: str) -> int:
    rows = (await ac.get(f"/api/entitlements?source_id={source_id}&limit=200")).json()
    items = rows["items"] if isinstance(rows, dict) else rows
    for row in items:
        if row["name"] == name:
            return row["id"]
    raise AssertionError(f"{name} entitlement not found")


def _policy_payload(admins_id: int, devs_id: int, **overrides) -> dict:
    payload = {
        "name": "admins vs devs",
        "severity": "high",
        "enforcement": "block",
        "is_active": True,
        "side_a": [{"type": "entitlement", "entitlement_id": admins_id, "label": "admins"}],
        "side_b": [{"type": "entitlement", "entitlement_id": devs_id, "label": "devs"}],
    }
    payload.update(overrides)
    return payload


async def test_policies_crud_and_contract(admin_client: AsyncClient) -> None:
    source = await _seed_source(admin_client)
    admins = await _entitlement(admin_client, source["id"], "admins")
    devs = await _entitlement(admin_client, source["id"], "devs")

    created = await admin_client.post("/api/policies", json=_policy_payload(admins, devs))
    assert created.status_code == 201, created.text
    policy = created.json()
    assert set(policy) == {
        "id",
        "name",
        "description",
        "severity",
        "enforcement",
        "is_active",
        "owner_identity_id",
        "owner_name",
        "side_a",
        "side_b",
        "source_scope",
        "is_example",
        "created_by",
        "last_evaluated_at",
        "created_at",
        "updated_at",
        "open_violations",
        "acknowledged_violations",
        "violation_counts",
    }
    assert set(policy["side_a"][0]) == {
        "type",
        "ref",
        "label",
        "entitlement_id",
        "access_profile_id",
        "catalog_key",
        "catalog_role_id",
        "found",
        "entitlement_count",
    }

    # Update + delete round-trip.
    renamed = await admin_client.put(f"/api/policies/{policy['id']}", json={"name": "renamed"})
    assert renamed.status_code == 200, renamed.text
    assert (await admin_client.delete(f"/api/policies/{policy['id']}")).status_code == 204


async def test_auditor_read_only_on_policies_violations_risk(
    client: AsyncClient, seeded_db
) -> None:
    await _login(client)
    source = await _seed_source(client)
    admins = await _entitlement(client, source["id"], "admins")
    devs = await _entitlement(client, source["id"], "devs")
    bob = await _identity_id(client, "bob@example.com")
    await _make_user(client, "watcher", "auditor", bob)
    await _logout(client)
    await _login(client, "watcher", PASSWORD)

    assert (await client.get("/api/policies")).status_code == 200
    assert (await client.get("/api/violations")).status_code == 200
    assert (await client.get("/api/risk")).status_code == 200
    assert (await client.get("/api/risk/settings")).status_code == 200
    assert (
        await client.post("/api/policies", json=_policy_payload(admins, devs))
    ).status_code == 403
    assert (await client.post("/api/policies/evaluate")).status_code == 403
    assert (await client.post("/api/risk/evaluate")).status_code == 403
    assert (await client.put("/api/risk/settings", json={})).status_code == 403
    assert (
        await client.post("/api/violations/acknowledge", json={"ids": [1], "note": "x"})
    ).status_code == 403
    assert (await client.post("/api/violations/reopen", json={"ids": [1]})).status_code == 403


async def test_policy_requires_disjoint_sides(admin_client: AsyncClient) -> None:
    source = await _seed_source(admin_client)
    admins = await _entitlement(admin_client, source["id"], "admins")
    response = await admin_client.post("/api/policies", json=_policy_payload(admins, admins))
    assert response.status_code == 400
    assert response.json()["detail"] == "The two sides of a policy must be disjoint"


async def test_policies_check_whatif(admin_client: AsyncClient) -> None:
    source = await _seed_source(admin_client)
    admins = await _entitlement(admin_client, source["id"], "admins")
    devs = await _entitlement(admin_client, source["id"], "devs")
    alice = await _identity_id(admin_client, "alice@example.com")

    created = await admin_client.post("/api/policies", json=_policy_payload(admins, devs))
    policy = created.json()

    check = await admin_client.post(
        "/api/policies/check", json={"identity_id": alice, "entitlement_ids": [devs]}
    )
    assert check.status_code == 200, check.text
    body = check.json()
    assert body["blocked"] is True
    assert body["violations"][0]["policy_id"] == policy["id"]
    assert set(body["violations"][0]) == {
        "policy_id",
        "policy_name",
        "severity",
        "enforcement",
        "evidence",
    }


async def test_violations_csv_columns_and_risk_contract(admin_client: AsyncClient) -> None:
    await _seed_source(admin_client)
    await admin_client.post("/api/policies/evaluate")

    listed = await admin_client.get("/api/violations")
    assert listed.status_code == 200
    assert set(listed.json()) == {"items", "total", "counts"}

    export = await admin_client.get("/api/violations/export.csv")
    assert export.status_code == 200
    assert export.text.splitlines()[0].split(",") == [
        "id",
        "policy",
        "severity",
        "enforcement",
        "status",
        "identity",
        "email",
        "department",
        "first_seen_at",
        "last_seen_at",
        "resolved_at",
        "ack_by",
        "ack_note",
        "evidence",
    ]

    risk_export = await admin_client.get("/api/risk/export.csv")
    assert risk_export.status_code == 200
    assert risk_export.text.splitlines()[0].split(",") == [
        "identity_id",
        "identity",
        "username",
        "email",
        "department",
        "risk_score",
        "risk_level",
        "signals",
    ]


async def test_risk_settings_and_evaluate(admin_client: AsyncClient) -> None:
    settings = await admin_client.get("/api/risk/settings")
    assert settings.status_code == 200
    assert set(settings.json()) == {
        "dormant_after_days",
        "privileged_count_threshold",
        "service_account_patterns",
        "weights",
        "medium_threshold",
        "high_threshold",
        "enabled",
        "updated_by",
        "updated_at",
        "default_weights",
        "default_patterns",
        "default_thresholds",
        "signal_labels",
    }

    updated = await admin_client.put(
        "/api/risk/settings", json={"medium_threshold": 30, "high_threshold": 60}
    )
    assert updated.status_code == 200, updated.text

    evaluated = await admin_client.post("/api/risk/evaluate")
    assert evaluated.status_code == 200
    assert set(evaluated.json()) == {
        "identities_evaluated",
        "signals_opened",
        "signals_updated",
        "signals_resolved",
    }


async def test_identity_detail_risk_and_violations(admin_client: AsyncClient) -> None:
    await _seed_source(admin_client)
    alice = await _identity_id(admin_client, "alice@example.com")
    risk = await admin_client.get(f"/api/identities/{alice}/risk")
    assert risk.status_code == 200
    assert set(risk.json()) == {"identity", "signals"}
    violations = await admin_client.get(f"/api/identities/{alice}/violations")
    assert violations.status_code == 200
    assert set(violations.json()) == {"items", "total"}


async def test_dashboard_counts(admin_client: AsyncClient) -> None:
    await _seed_source(admin_client)
    dashboard = (await admin_client.get("/api/dashboard")).json()
    assert set(dashboard["policy_violations"]) == {"open", "high"}
    assert set(dashboard["risk"]) == {"high", "medium", "low", "by_signal"}


async def test_policies_check_reviewer_scoped_to_own_identity(
    client: AsyncClient, seeded_db
) -> None:
    await _login(client)
    source = await _seed_source(client)
    devs = await _entitlement(client, source["id"], "devs")
    alice = await _identity_id(client, "alice@example.com")
    bob = await _identity_id(client, "bob@example.com")
    await _make_user(client, "reviewer1", "reviewer", bob)
    await _logout(client)
    await _login(client, "reviewer1", PASSWORD)

    # A reviewer checking somebody else's identity is refused.
    response = await client.post(
        "/api/policies/check", json={"identity_id": alice, "entitlement_ids": [devs]}
    )
    assert response.status_code == 403
    assert "own" in response.json()["detail"]
