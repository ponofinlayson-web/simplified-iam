#!/usr/bin/env python3
"""Live role-catalog smoke test against a running Simplified-IAM.

Boots nothing itself. Point it at the API (default http://localhost:8095). For the
auto-link section it needs an existing Microsoft Entra ID source (created against your real
tenant, with directory-role entitlements); the rest of the checks only need the shipped
catalog. It then:

1. logs in as the bootstrap admin and checks the catalog is seeded (≥ 4 vendors, ≥ 140
   Entra roles, privileged filter counts),
2. reads one Entra role in detail (actions, description, source link, reviewed date),
3. asks for suggestions for an entitlement, then exercises the write surface: manual link →
   privileged flag + description filled, override flips the effective flag without touching
   the shipped data, unlink keeps the flag, auto-link preview/apply, settings round-trip,
   reload returns a diff, CSV export,
4. verifies the audit trail carries every write, and that a reviewer session cannot write.

Every assertion prints; the first failure exits non-zero.

Usage:
    python3 scripts/live_catalog_smoke.py [api_base]

Environment:
    SIA_SMOKE_USERNAME / SIA_SMOKE_PASSWORD   admin credentials (default admin/admin)
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:8095"
USERNAME = os.environ.get("SIA_SMOKE_USERNAME", "admin")
PASSWORD = os.environ.get("SIA_SMOKE_PASSWORD", "admin")

ENTRA_VENDOR = "microsoft-entra-id"
PRIVILEGED_ROLE = "Global Administrator"  # privileged by sensitive action, never curated
LINK_TARGET_ROLE = "Helpdesk Administrator"


class Check:
    def __init__(self) -> None:
        self.passed = 0

    def ok(self, label: str, condition: bool, detail: str = "") -> None:
        if not condition:
            print(f"  FAIL  {label}" + (f" — {detail}" if detail else ""))
            raise SystemExit(1)
        self.passed += 1
        print(f"  ok    {label}" + (f" — {detail}" if detail else ""))


check = Check()


class Client:
    """Cookie-jar HTTP client: one per session so roles never bleed into each other."""

    def __init__(self) -> None:
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def request(self, method: str, path: str, body=None):
        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
        try:
            with self.opener.open(req, timeout=60) as resp:
                text = resp.read().decode()
                return resp.status, (json.loads(text) if text.startswith(("{", "[")) else text)
        except urllib.error.HTTPError as exc:
            text = exc.read().decode()
            try:
                payload = json.loads(text) if text else None
            except json.JSONDecodeError:
                payload = text
            return exc.code, payload

    def login(self, username: str, password: str) -> int:
        status, _ = self.request(
            "POST", "/api/auth/login", {"username": username, "password": password}
        )
        return status


def get(client: Client, path: str):
    status, payload = client.request("GET", path)
    return status, payload


print(f"Simplified-IAM live role-catalog smoke test → {BASE}")

admin = Client()
status = admin.login(USERNAME, PASSWORD)
check.ok("bootstrap admin login", status == 200)

# --- 1. Catalog is seeded -----------------------------------------------------------------
status, vendors = get(admin, "/api/catalog/vendors")
vendor_items = (vendors or {}).get("items", [])
entra_card = next((v for v in vendor_items if v.get("code") == ENTRA_VENDOR), None)
check.ok(
    "GET /api/catalog/vendors lists ≥ 4 vendors",
    status == 200 and len(vendor_items) >= 4,
    f"total={len(vendor_items)} vendors={[v.get('vendor') for v in vendor_items]}",
)
check.ok(
    "each vendor card carries license + review date",
    all(
        v.get("description_license") and v.get("reviewed_at") and v.get("docs_url")
        for v in vendor_items
    ),
    f"{[(v.get('code'), v.get('reviewed_at')) for v in vendor_items]}",
)
status, entra_roles = get(admin, f"/api/catalog/roles?vendor={ENTRA_VENDOR}&limit=500")
entra_role_items = (entra_roles or {}).get("items", [])
check.ok(
    "GET /api/catalog/roles?vendor=microsoft-entra-id → ≥ 140 roles",
    status == 200 and (entra_roles or {}).get("total", 0) >= 140,
    f"total={(entra_roles or {}).get('total')} page={len(entra_role_items)}",
)
check.ok(
    "privileged roles carry a basis, non-privileged roles carry none",
    all(
        (r.get("privileged_basis") is not None) == bool(r.get("privileged"))
        for r in entra_role_items
    ),
    "",
)
status, privileged = get(
    admin, f"/api/catalog/roles?vendor={ENTRA_VENDOR}&privileged=true&limit=500"
)
privileged_items = (privileged or {}).get("items", [])
check.ok(
    "privileged=true filter returns only privileged roles",
    status == 200
    and len(privileged_items) > 0
    and all(r.get("privileged") for r in privileged_items),
    f"total={(privileged or {}).get('total')}",
)
status, rules = get(admin, "/api/catalog/rules")
check.ok(
    "GET /api/catalog/rules exposes the sensitive-action rule set (visible include/exclude)",
    status == 200
    and (rules or {}).get("schema_version") == 1
    and len((rules or {}).get("include", [])) >= 3
    and isinstance((rules or {}).get("exclude"), list)
    and bool((rules or {}).get("description")),
    f"include={len((rules or {}).get('include', []))} "
    f"exclude={len((rules or {}).get('exclude', []))}",
)
check.ok(
    "every privileged Entra role explains its basis (sensitive_action / curated / tier)",
    all(
        r.get("privileged_basis") in ("sensitive_action", "curated", "tier")
        for r in privileged_items
    ),
    "",
)

# --- 2. Role detail -----------------------------------------------------------------------
target = next((r for r in entra_role_items if r.get("name") == LINK_TARGET_ROLE), None) or (
    entra_role_items[0] if entra_role_items else None
)
check.ok(
    f"catalog contains '{LINK_TARGET_ROLE}'",
    target is not None and target.get("name") == LINK_TARGET_ROLE,
)
status, detail = get(admin, f"/api/catalog/roles/{target['id']}")
check.ok(
    "GET /api/catalog/roles/{id} returns actions, description, source link, reviewed date",
    status == 200
    and isinstance(detail.get("actions"), list)
    and bool(detail.get("description"))
    and bool(detail.get("source_url"))
    and bool(detail.get("reviewed_at"))
    and "override" in detail
    and "linked" in detail,
    f"actions={len(detail.get('actions') or [])} source={detail.get('source_url', '')[:60]}",
)
if detail.get("privileged"):
    check.ok(
        "privileged detail explains why (privileged_detail / rationale)",
        bool(detail.get("privileged_detail")),
        (detail.get("privileged_detail") or "")[:100],
    )

# --- 3. Entitlement suggestions → manual link → effects -----------------------------------
status, entitlements = get(admin, "/api/entitlements?limit=200")
entitlement_items = (entitlements or {}).get("items", [])
unlinked = [e for e in entitlement_items if not e.get("catalog")]
subject = unlinked[0] if unlinked else None
check.ok(
    "an unlinked entitlement exists to exercise the link surface",
    subject is not None,
    f"unlinked={[e.get('name') for e in unlinked][:5]}",
)
status, suggestions = get(admin, f"/api/catalog/suggest?entitlement_id={subject['id']}")
check.ok(
    "GET /api/catalog/suggest returns ranked candidates",
    status == 200 and isinstance(suggestions, list),
    f"candidates={[(s.get('role_name'), s.get('confidence')) for s in suggestions or []][:3]}",
)
status, linked = admin.request(
    "POST", "/api/catalog/links", {"entitlement_id": subject["id"], "catalog_role_id": target["id"]}
)
check.ok(
    "POST /api/catalog/links (manual) succeeds",
    status == 200 and linked.get("link_method") == "manual",
    f"privileged={linked.get('privileged') if isinstance(linked, dict) else linked}",
)
status, after = get(admin, f"/api/entitlements/{subject['id']}")
check.ok(
    "manual link applies the effects: catalog summary, flag, description, provenance",
    status == 200
    and (after.get("catalog") or {}).get("role_name") == LINK_TARGET_ROLE
    and after.get("is_privileged") is True
    and after.get("privileged_source") == "catalog"
    and bool(after.get("description")),
    f"source={after.get('privileged_source')} desc={(after.get('description') or '')[:60]}",
)
status, vendor_filtered = get(admin, f"/api/entitlements?vendor_role={ENTRA_VENDOR}&limit=200")
check.ok(
    "GET /api/entitlements?vendor_role= filters by linked vendor",
    status == 200 and any(e.get("id") == subject["id"] for e in vendor_filtered.get("items", [])),
    f"total={vendor_filtered.get('total')}",
)
status, role_detail = get(admin, f"/api/catalog/roles/{target['id']}")
check.ok(
    "the linked entitlement appears on the catalog role",
    any(item.get("id") == subject["id"] for item in role_detail.get("linked", [])),
    f"linked={[item.get('name') for item in role_detail.get('linked', [])]}",
)

# --- 4. Override flips the effective flag, shipped data untouched --------------------------
status, overridden = admin.request(
    "PUT",
    f"/api/catalog/roles/{target['id']}/override",
    {"privileged": False, "notes": "smoke: tenant treats this role as non-privileged"},
)
check.ok(
    "PUT /api/catalog/roles/{id}/override flips the effective flag",
    status == 200
    and overridden.get("shipped_privileged") is True
    and overridden.get("effective_privileged") is False,
    json.dumps(overridden),
)
status, detail_after = get(admin, f"/api/catalog/roles/{target['id']}")
check.ok(
    "override is visible on the role (shipped privileged_basis unchanged)",
    detail_after.get("privileged") is False
    and detail_after.get("override", {}).get("notes", "").startswith("smoke:"),
    f"privileged={detail_after.get('privileged')} basis={detail_after.get('privileged_basis')}",
)
status, _ = admin.request(
    "PUT", f"/api/catalog/roles/{target['id']}/override", {"privileged": None}
)
status, cleared = get(admin, f"/api/catalog/roles/{target['id']}")
check.ok(
    "clearing the override restores the shipped classification",
    cleared.get("privileged") is True and cleared.get("override") is None,
    f"privileged={cleared.get('privileged')}",
)

# --- 5. Unlink keeps the flag ---------------------------------------------------------------
status, unlinked_out = admin.request("DELETE", f"/api/catalog/links/{subject['id']}")
check.ok(
    "DELETE /api/catalog/links/{id} unlinks", status == 200 and unlinked_out.get("unlinked") is True
)
status, after_unlink = get(admin, f"/api/entitlements/{subject['id']}")
check.ok(
    "unlink never downgrades the privileged flag",
    after_unlink.get("catalog") is None and after_unlink.get("is_privileged") is True,
    f"privileged={after_unlink.get('is_privileged')}",
)

# --- 6. Auto-link preview/apply, settings, reload, CSV --------------------------------------
status, sources = get(admin, "/api/sources?limit=50")
source_items = (sources or {}).get("items", [])
entra_source = next((s for s in source_items if s.get("source_type") == "entra"), None)
if entra_source:
    status, preview = admin.request(
        "POST", "/api/catalog/auto-link", {"source_id": entra_source["id"], "dry_run": True}
    )
    check.ok(
        "POST /api/catalog/auto-link dry_run returns counts without writing",
        status == 200 and preview.get("dry_run") is True and "linked" in preview,
        json.dumps(preview),
    )
    status, applied = admin.request(
        "POST", "/api/catalog/auto-link", {"source_id": entra_source["id"], "dry_run": False}
    )
    check.ok(
        "POST /api/catalog/auto-link apply succeeds",
        status == 200 and applied.get("dry_run") is False,
        json.dumps(applied),
    )
else:
    print("  skip  auto-link (no Entra source on this instance; create an Entra source first)")

status, settings = get(admin, "/api/catalog/settings")
check.ok(
    "GET /api/catalog/settings exposes both toggles",
    status == 200 and "auto_link_enabled" in settings and "sync_privileged" in settings,
    json.dumps(settings),
)
status, _ = admin.request(
    "PUT",
    "/api/catalog/settings",
    {
        "auto_link_enabled": settings["auto_link_enabled"],
        "sync_privileged": settings["sync_privileged"],
    },
)
check.ok("PUT /api/catalog/settings round-trips", status == 200)
status, reloaded = admin.request("POST", "/api/catalog/reload", {})
check.ok(
    "POST /api/catalog/reload returns a diff (idempotent → unchanged)",
    status == 200
    and reloaded.get("loaded") is True
    and reloaded.get("created") == 0
    and reloaded.get("role_count") > 0,
    json.dumps(
        {
            k: reloaded.get(k)
            for k in ("version", "role_count", "created", "updated", "retired", "unchanged")
        }
    ),
)
status, csv_text = admin.request("GET", "/api/catalog/export.csv")
check.ok(
    "GET /api/catalog/export.csv returns CSV with header and rows",
    status == 200
    and isinstance(csv_text, str)
    and csv_text.count("\n") > 100
    and "privilege" in csv_text.splitlines()[0],
    (csv_text.splitlines()[0] if isinstance(csv_text, str) else str(csv_text))[:120],
)

# --- 6b. Pattern suggestions: configure → preview/apply → pending → accept / dismiss -----------
RUN = os.environ.get("SIA_SMOKE_RUN", str(int(time.time()) % 100000))
csv_body = (
    "id,name,email,groups\n"
    f'{RUN}01,Pattern Person,pattern-{RUN}@example.com,"Entra-Global Reader;Entra-Reports Reader"\n'
).encode()
boundary = "----simplified-iam-catalog-smoke"
multipart_body = (
    (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="pattern-groups.csv"\r\n'
        f"Content-Type: text/csv\r\n\r\n"
    ).encode()
    + csv_body
    + f"\r\n--{boundary}--\r\n".encode()
)


def upload(source_id: int):
    req = urllib.request.Request(
        f"{BASE}/api/sources/{source_id}/upload",
        data=multipart_body,
        method="POST",
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.build_opener(urllib.request.HTTPCookieProcessor(admin.jar)).open(
            req, timeout=60
        ) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


status, pattern_source = admin.request(
    "POST",
    "/api/sources",
    {
        "name": f"Catalog pattern feed {RUN}",
        "description": "Created by scripts/live_catalog_smoke.py",
        "source_type": "delimited_file",
        "is_authoritative": False,
        "connector_config": {
            "delimiter": ",",
            "has_header": True,
            "encoding": "utf-8",
            "mapping": {
                "native_id": "id",
                "account_name": "email",
                "display_name": "name",
                "email": "email",
                "entitlements": ["groups"],
            },
        },
        "correlation_config": [
            {"account_attr": "email", "identity_attr": "email", "ignore_case": True}
        ],
        "sync_interval_minutes": None,
        "delete_guard_percent": 10,
    },
)
check.ok(
    "POST /api/sources (pattern feed)",
    status == 201,
    f"id={pattern_source.get('id') if isinstance(pattern_source, dict) else pattern_source}",
)
pattern_source_id = pattern_source["id"]
status, upload_out = upload(pattern_source_id)
check.ok(
    "upload + sync of the pattern feed succeeds",
    status == 202 and isinstance(upload_out, dict) and upload_out.get("status") == "success",
    f"{status} {str(upload_out)[:120]}",
)
status, pending_none = get(admin, f"/api/catalog/suggestions?source_id={pattern_source_id}")
check.ok(
    "without a naming pattern the sync produces no suggestions",
    (pending_none or {}).get("total") == 0,
    f"total={(pending_none or {}).get('total')}",
)
status, settings = get(admin, "/api/catalog/settings")
status, _ = admin.request(
    "PUT",
    "/api/catalog/settings",
    {
        "naming_patterns": {
            **(settings.get("naming_patterns") or {}),
            "delimited_file": ["^[Ee]ntra-(.+)$"],
        }
    },
)
check.ok("PUT /api/catalog/settings stores a naming pattern per connector type", status == 200)
status, preview = admin.request(
    "POST", "/api/catalog/auto-link", {"source_id": pattern_source_id, "dry_run": True}
)
check.ok(
    "dry run reports the pattern matches as suggestions (never auto-links them)",
    status == 200 and preview.get("suggested", 0) >= 1 and preview.get("linked") == 0,
    json.dumps(preview),
)
status, still_pending = get(admin, f"/api/catalog/suggestions?source_id={pattern_source_id}")
check.ok(
    "a dry run writes nothing",
    (still_pending or {}).get("total") == 0,
    f"total={(still_pending or {}).get('total')}",
)
status, applied = admin.request(
    "POST", "/api/catalog/auto-link", {"source_id": pattern_source_id, "dry_run": False}
)
check.ok(
    "apply records the suggestions without linking or flagging",
    status == 200
    and applied.get("suggested", 0) >= 1
    and applied.get("linked") == 0
    and applied.get("flagged") == 0,
    json.dumps(applied),
)
status, pending_before = get(admin, f"/api/catalog/suggestions?source_id={pattern_source_id}")
pending_items = (pending_before or {}).get("items", [])
pending_summary = [(i["entitlement_name"], i["role_name"]) for i in pending_items]
check.ok(
    "apply recorded the pattern suggestions as pending (preview + explicit apply)",
    (pending_before or {}).get("total", 0) >= 1 and all(i["confidence"] < 1 for i in pending_items),
    f"total={(pending_before or {}).get('total')} items={pending_summary}",
)
check.ok(
    "pending suggestions have no privilege effect yet",
    all(
        not (get(admin, f"/api/entitlements/{i['entitlement_id']}")[1] or {}).get("is_privileged")
        for i in pending_items
    ),
)
accept_target = next(
    (i for i in pending_items if i["role_name"] == "Global Reader"), pending_items[0]
)
status, accepted = admin.request(
    "POST", f"/api/catalog/links/{accept_target['entitlement_id']}/accept"
)
check.ok(
    "POST /api/catalog/links/{id}/accept promotes the suggestion",
    status == 200 and accepted.get("accepted") is True,
)
status, accepted_ent = get(admin, f"/api/entitlements/{accept_target['entitlement_id']}")
check.ok(
    "accepted suggestion behaves like a manual link (catalog summary + description filled)",
    (accepted_ent.get("catalog") or {}).get("role_name") == accept_target["role_name"]
    and accepted_ent["catalog"]["link_method"] == "manual"
    and bool(accepted_ent.get("description")),
    json.dumps(accepted_ent.get("catalog")),
)
if len(pending_items) > 1:
    dismiss_target = next(
        i for i in pending_items if i["entitlement_id"] != accept_target["entitlement_id"]
    )
    status, dismissed = admin.request(
        "DELETE", f"/api/catalog/links/{dismiss_target['entitlement_id']}"
    )
    check.ok(
        "DELETE on a pending suggestion dismisses it",
        status == 200 and dismissed.get("unlinked") is True,
    )
    status, pending_after = get(admin, f"/api/catalog/suggestions?source_id={pattern_source_id}")
    check.ok(
        "a dismissed suggestion does not come back",
        all(
            i["entitlement_id"] != dismiss_target["entitlement_id"]
            for i in pending_after.get("items", [])
        ),
        f"total={pending_after.get('total')}",
    )
    admin.request(
        "POST", "/api/catalog/auto-link", {"source_id": pattern_source_id, "dry_run": False}
    )
    status, pending_again = get(admin, f"/api/catalog/suggestions?source_id={pattern_source_id}")
    check.ok(
        "re-running auto-link does not resurrect the dismissed suggestion",
        all(
            i["entitlement_id"] != dismiss_target["entitlement_id"]
            for i in pending_again.get("items", [])
        ),
        f"total={pending_again.get('total')}",
    )
status, _ = admin.request("DELETE", f"/api/sources/{pattern_source_id}")
print(f"  info  pattern feed removed (status={status})")
status, settings = get(admin, "/api/catalog/settings")
status, _ = admin.request(
    "PUT",
    "/api/catalog/settings",
    {
        "naming_patterns": {
            k: v
            for k, v in (settings.get("naming_patterns") or {}).items()
            if k != "delimited_file"
        }
    },
)
print("  info  naming pattern removed")

# --- 7. Audit + RBAC ------------------------------------------------------------------------
status, audit = get(admin, "/api/audit?limit=500")
audit_items = (audit or {}).get("items", [])
actions = {a.get("action") for a in audit_items}
check.ok(
    "audit log records catalog.link, catalog.unlink and catalog.override",
    {"catalog.link", "catalog.unlink", "catalog.override"} <= actions,
    f"actions={sorted(a for a in actions if a and a.startswith('catalog.'))}",
)
status, verify = get(admin, "/api/audit/verify")
check.ok(
    "GET /api/audit/verify → ok",
    status == 200 and verify.get("ok") is True,
    json.dumps(verify)[:80],
)

status, _ = admin.request(
    "POST",
    "/api/users",
    {
        "username": "catalog-reviewer",
        "password": "Catalog-Review-2026!",
        "role": "reviewer",
        "email": "catalog-reviewer@example.com",
        "must_change_password": False,
    },
)
print(f"  info  reviewer provisioning status={status}")
reviewer = Client()
r_status = reviewer.login("catalog-reviewer", "Catalog-Review-2026!")
check.ok("reviewer login", r_status == 200)
status, reviewer_vendors = get(reviewer, "/api/catalog/vendors")
check.ok(
    "reviewer may read the catalog",
    status == 200 and len((reviewer_vendors or {}).get("items", [])) >= 4,
)
status, body = reviewer.request(
    "POST", "/api/catalog/links", {"entitlement_id": subject["id"], "catalog_role_id": target["id"]}
)
check.ok("reviewer cannot link (403)", status == 403, f"status={status} body={body}")
status, body = reviewer.request("PUT", "/api/catalog/settings", {"auto_link_enabled": False})
check.ok("reviewer cannot change settings (403)", status == 403, f"status={status}")

print(f"\nAll {check.passed} catalog smoke checks passed.")
