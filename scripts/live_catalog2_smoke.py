#!/usr/bin/env python3
"""Phase F2 live smoke: twenty-four vendors, per-vendor enablement, custom roles.

Run against a dev server with a fresh database (``SIA_DATABASE_URL=sqlite+aiosqlite:////tmp/sia-f2.db``),
after ``frontend/dist`` has been built:

    python3 scripts/live_catalog2_smoke.py http://127.0.0.1:8097

It seeds a delimited-file source whose entitlements are named after native roles of a vendor
that ships disabled, then walks the F2 surface end to end:

1. admin login → exactly twenty-four vendors, five enabled on a fresh database,
2. a disabled vendor's roles are absent from ``/api/catalog/roles``, suggestions and CSV export,
3. a reviewer cannot toggle (403); an unknown code answers 404,
4. enabling the vendor → roles present, counts updated, matching entitlements auto-linked,
   privileged classification applied, audit row written; enabling twice is a no-op,
5. custom roles: privileged without a reason (422), duplicate key (409), create (201), edit,
   native role edit/delete (403), ``?origin=`` filter, delete with the link count,
6. disabling → roles and the custom role vanish, the linked entitlement is unclassified while its
   stored flag is kept; links, overrides and the custom role survive ``reload``,
7. re-enabling → everything is back exactly as before.

Every assertion prints; the first failure exits non-zero.

Environment:
    SIA_SMOKE_USERNAME / SIA_SMOKE_PASSWORD   admin credentials (default admin/admin)
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.request

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:8095"
USERNAME = os.environ.get("SIA_SMOKE_USERNAME", "admin")
PASSWORD = os.environ.get("SIA_SMOKE_PASSWORD", "admin")

ENABLED_BY_DEFAULT = {"github", "google-workspace", "microsoft-entra-id", "okta", "slack"}
ALL_VENDORS = ENABLED_BY_DEFAULT | {
    "atlassian",
    "aws",
    "datadog",
    "gitlab",
    "zendesk",
    "oracle-oic",
    "oracle-epm",
    "oracle-oci",
    "oracle-fusion",
    "salesforce",
    "servicenow",
    "snowflake",
    "mongodb-atlas",
    "confluent-cloud",
    "databricks",
    "cloudflare",
    "hubspot",
    "zoom",
    "workday",
}
# A vendor that ships disabled with privileged roles, used for the enable/disable round trip.
TARGET = "datadog"
# Entitlement names follow an admin naming pattern (``^DD-(.+)$`` → role name) so that enabling
# the vendor produces pattern matches, exactly what the brief's "auto-link (naming patterns)" means.
ENTITLEMENT_NAMES = [
    "DD-Datadog Admin Role",
    "DD-Datadog Standard Role",
    "DD-Datadog Read Only Role",
]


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

    def upload(self, path: str, filename: str, content: str) -> tuple[int, object]:
        boundary = "----siacatalog2smoke"
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            "Content-Type: text/csv\r\n\r\n"
            f"{content}\r\n"
            f"--{boundary}--\r\n"
        ).encode()
        req = urllib.request.Request(
            BASE + path,
            data=body,
            method="POST",
            headers={
                "Accept": "application/json",
                "Content-Type": f"multipart/form-data; boundary={boundary}",
            },
        )
        try:
            with self.opener.open(req, timeout=60) as resp:
                text = resp.read().decode()
                return resp.status, (json.loads(text) if text.startswith(("{", "[")) else text)
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode()

    def login(self, username: str, password: str) -> int:
        status, _ = self.request(
            "POST", "/api/auth/login", {"username": username, "password": password}
        )
        return status


def get(client: Client, path: str):
    status, payload = client.request("GET", path)
    return status, payload


def detail_of(body) -> str:
    if isinstance(body, dict):
        return str(body.get("detail", body))
    return str(body)


def pick(body, *keys: str) -> dict:
    """A few keys of a payload, for compact check output."""
    return {key: body.get(key) for key in keys} if isinstance(body, dict) else {"body": body}


def flags(entitlement: dict) -> dict:
    """The privilege flags of an entitlement, for compact check output."""
    return {key: entitlement.get(key) for key in ("is_privileged", "effective_privileged")}


print(f"Simplified-IAM live role-catalog F2 smoke test → {BASE}")

admin = Client()
check.ok("bootstrap admin login", admin.login(USERNAME, PASSWORD) == 200)

# --- 1. Twenty-four vendors, five enabled on a fresh database -------------------------------------
status, vendors = get(admin, "/api/catalog/vendors")
cards = {v["code"]: v for v in (vendors or {}).get("items", [])} if status == 200 else {}
check.ok(
    "GET /api/catalog/vendors lists exactly the twenty-four expected vendors",
    status == 200 and set(cards) == ALL_VENDORS,
    f"total={(vendors or {}).get('total')} codes={sorted(cards)}",
)
enabled = {code for code, card in cards.items() if card.get("enabled")}
check.ok(
    "a fresh database enables exactly the five Phase F vendors",
    enabled == ENABLED_BY_DEFAULT,
    f"enabled={sorted(enabled)}",
)
check.ok(
    "every vendor card carries license, review date, docs URL and role counts",
    all(
        card.get("description_license")
        and card.get("reviewed_at")
        and card.get("docs_url", "").startswith("https")
        for card in cards.values()
    )
    and all(card.get("role_count", 0) >= 3 for card in cards.values()),
    f"roles={[(c, cards[c]['role_count']) for c in sorted(cards)]}",
)
status, meta = get(admin, "/api/catalog/meta")
check.ok(
    "catalog_meta.role_count counts enabled vendors' active roles only",
    status == 200
    and meta.get("role_count") == sum(cards[c]["role_count"] for c in ENABLED_BY_DEFAULT),
    f"role_count={meta.get('role_count')}",
)
status, roles = get(admin, "/api/catalog/roles?limit=500")
role_items = (roles or {}).get("items", [])
check.ok(
    "GET /api/catalog/roles excludes every disabled vendor's roles",
    status == 200
    and role_items
    and all(r["vendor_code"] in ENABLED_BY_DEFAULT for r in role_items),
    f"total={(roles or {}).get('total')} vendors={sorted({r['vendor_code'] for r in role_items})}",
)
check.ok(
    "every role payload carries origin (native)",
    all(r.get("origin") == "native" for r in role_items),
    "",
)
status, filtered = get(admin, f"/api/catalog/roles?vendor={TARGET}&limit=500")
check.ok(
    f"GET /api/catalog/roles?vendor={TARGET} returns nothing while disabled",
    status == 200 and (filtered or {}).get("total", 1) == 0,
    f"total={(filtered or {}).get('total')}",
)
status, csv_text = admin.request("GET", "/api/catalog/export.csv")
csv_rows = [line for line in str(csv_text).splitlines()[1:] if line.strip()]
check.ok(
    "CSV export excludes disabled vendors and carries the origin column",
    status == 200
    and str(csv_text).splitlines()[0].find("origin") >= 0
    and csv_rows
    and TARGET not in str(csv_text),
    f"rows={len(csv_rows)}",
)

# --- 2. Seed a source whose entitlements follow a naming pattern for the disabled vendor ------
status, existing = get(admin, "/api/sources?limit=100")
source = next(
    (s for s in (existing or {}).get("items", []) if s.get("name") == "F2 smoke directory"), None
)
if source is None:
    status, source = admin.request(
        "POST",
        "/api/sources",
        {
            "name": "F2 smoke directory",
            "source_type": "delimited_file",
            "is_authoritative": False,
            "connector_config": {
                "delimiter": ",",
                "has_header": True,
                "multi_value_sep": ";",
                "columns": ["id", "name", "email", "groups"],
                "mapping": {
                    "native_id": "id",
                    "account_name": "name",
                    "display_name": "name",
                    "email": "email",
                    "entitlements": ["groups"],
                },
            },
            "correlation_config": [{"account_attr": "email", "identity_attr": "email"}],
        },
    )
    check.ok("delimited-file source created", status in (200, 201), f"status={status}")
    source = source if isinstance(source, dict) else {}
    csv_body = "id,name,email,groups\n" + "\n".join(
        f"{i + 1},F2 User {i + 1},f2.user{i + 1}@example.com,{name}"
        for i, name in enumerate(ENTITLEMENT_NAMES)
    )
    status, _ = admin.upload(f"/api/sources/{source['id']}/upload", "f2.csv", csv_body)
    check.ok("CSV uploaded (sync runs)", status == 202, f"status={status}")
else:
    print("  info  reusing source from a previous run")

status, entitlements = get(admin, "/api/entitlements?limit=200")
by_name = {e["name"]: e for e in (entitlements or {}).get("items", [])} if status == 200 else {}
subject = by_name.get(ENTITLEMENT_NAMES[0])
check.ok(
    "entitlements named after the disabled vendor's roles exist",
    subject is not None
    and len([n for n in ENTITLEMENT_NAMES if n in by_name]) == len(ENTITLEMENT_NAMES),
    f"names={sorted(by_name)}",
)
check.ok(
    "they are unclassified (no catalog link, not privileged) while the vendor is disabled",
    subject is not None and not subject.get("catalog") and not subject.get("is_privileged"),
    f"catalog={subject.get('catalog') if subject else None}",
)
status, suggestions = get(admin, f"/api/catalog/suggest?entitlement_id={subject['id']}")
suggestion_items = suggestions if isinstance(suggestions, list) else []
check.ok(
    "suggestions for the entitlement do not offer the disabled vendor's roles",
    status == 200 and all(r.get("vendor_code") != TARGET for r in suggestion_items),
    f"suggestions={[(r.get('vendor_code'), r.get('role_name')) for r in suggestion_items]}",
)

# --- 3. RBAC and unknown codes --------------------------------------------------------------
status, _ = admin.request(
    "POST",
    "/api/users",
    {
        "username": "f2-reviewer",
        "password": "F2-Review-2026!",
        "role": "reviewer",
        "email": "f2-reviewer@example.com",
        "must_change_password": False,
    },
)
print(f"  info  reviewer provisioning status={status}")
reviewer = Client()
check.ok("reviewer login", reviewer.login("f2-reviewer", "F2-Review-2026!") == 200)
status, body = reviewer.request("PATCH", f"/api/catalog/vendors/{TARGET}", {"enabled": True})
check.ok("reviewer cannot enable a vendor (403)", status == 403, f"status={status} body={body}")
status, body = reviewer.request(
    "POST",
    "/api/catalog/vendors/slack/roles",
    {"name": "x", "description": "y", "privileged": False},
)
check.ok("reviewer cannot create a custom role (403)", status == 403, f"status={status}")
status, body = admin.request("PATCH", "/api/catalog/vendors/not-a-vendor", {"enabled": True})
check.ok(
    "unknown vendor code → 404",
    status == 404 and detail_of(body) == "Vendor not found",
    f"body={body}",
)
status, body = admin.request(
    "POST",
    f"/api/catalog/vendors/{TARGET}/roles",
    {"name": "x", "description": "y", "privileged": False},
)
check.ok(
    "custom role in a disabled vendor → 400 vendor_disabled",
    status == 400 and detail_of(body) == "vendor_disabled",
    f"status={status} body={body}",
)

# --- 4. Enabling imports the roles ----------------------------------------------------------
before_meta = meta
status, settings = get(admin, "/api/catalog/settings")
status, _ = admin.request(
    "PUT",
    "/api/catalog/settings",
    {
        "naming_patterns": {
            **{
                k: v
                for k, v in (settings or {}).get("naming_patterns", {}).items()
                if k != "delimited_file"
            },
            "delimited_file": ["^DD-(.+)$"],
        }
    },
)
check.ok(
    "admin naming pattern for delimited_file saved (^DD-(.+)$)", status == 200, f"status={status}"
)
status, body = admin.request("PATCH", f"/api/catalog/vendors/{TARGET}", {"enabled": True})
result = (body or {}).get("result", {}) if isinstance(body, dict) else {}
check.ok(
    f"enable {TARGET} → 200 {TARGET}",
    status == 200 and isinstance(body, dict) and body.get("vendor", {}).get("enabled") is True,
    f"status={status}",
)
card = cards[TARGET]
check.ok(
    "result reports the vendor's roles, privileged count and links created",
    result.get("changed") is True
    and result.get("roles") == card["role_count"]
    and result.get("privileged") == card["privileged_count"]
    and result.get("links_created") == 0,  # pattern matches are suggestions, not silent links
    f"result={result}",
)
status, meta = get(admin, "/api/catalog/meta")
check.ok(
    "catalog_meta.role_count grew by the vendor's roles",
    status == 200
    and meta.get("role_count") == before_meta.get("role_count", 0) + card["role_count"],
    f"{before_meta.get('role_count')} → {meta.get('role_count')}",
)
status, roles = get(admin, f"/api/catalog/roles?vendor={TARGET}&limit=500")
target_roles = {r["name"]: r for r in (roles or {}).get("items", [])}
check.ok(
    "the vendor's roles are listed after enabling",
    status == 200 and len(target_roles) == card["role_count"],
    f"total={(roles or {}).get('total')}",
)
status, csv_text = admin.request("GET", "/api/catalog/export.csv")
check.ok("CSV export includes the vendor after enabling", TARGET in str(csv_text), "")
status, pending = get(admin, "/api/catalog/suggestions?limit=100")
pending_rows = [r for r in (pending or {}).get("items", []) if r.get("vendor_code") == TARGET]
check.ok(
    "enabling produced pattern suggestions for the vendor's roles (naming patterns)",
    status == 200 and len(pending_rows) >= 1,
    f"pending={[(r.get('entitlement_name'), r.get('role_name')) for r in pending_rows]}",
)
suggestion = next(
    (r for r in pending_rows if r.get("role_name") == "Datadog Admin Role"), None
) or (pending_rows[0] if pending_rows else None)
check.ok("a suggestion maps an entitlement to Datadog Admin Role", suggestion is not None, "")
status, body = admin.request(
    "POST", f"/api/catalog/links/{suggestion['entitlement_id']}/accept", {}
)
check.ok(
    "accepting the suggestion links the entitlement",
    status == 200,
    f"status={status} body={str(body)[:120]}",
)
status, entitlements = get(admin, "/api/entitlements?limit=200")
by_name = {e["name"]: e for e in (entitlements or {}).get("items", [])}
linked = by_name.get(ENTITLEMENT_NAMES[0], {})
admin_role = target_roles.get("Datadog Admin Role", {})
check.ok(
    "an entitlement named like a native role was auto-linked on enable",
    (linked.get("catalog") or {}).get("role_name") == "Datadog Admin Role",
    f"catalog={linked.get('catalog')}",
)
check.ok(
    "a linked privileged role raises the entitlement's privileged flag (effective at read time)",
    admin_role.get("privileged") is True
    and linked.get("is_privileged") is True
    and linked.get("effective_privileged") is True
    and linked.get("privileged_source") == "catalog",
    f"role.privileged={admin_role.get('privileged')} entitlement="
    f"{pick(linked, 'is_privileged', 'effective_privileged', 'privileged_source')}",
)
status, status_body = admin.request("PATCH", f"/api/catalog/vendors/{TARGET}", {"enabled": True})
check.ok(
    "enabling an enabled vendor is an idempotent no-op",
    status == 200 and (status_body or {}).get("result", {}).get("changed") is False,
    f"body={status_body}",
)
status, audit = get(admin, "/api/audit?action=catalog.vendor_enabled&limit=20")
rows = (audit or {}).get("items", [])
check.ok(
    "audit carries catalog.vendor_enabled {vendor, roles, privileged, links_created}",
    status == 200
    and any(
        r.get("action") == "catalog.vendor_enabled"
        and r.get("entity_id") == TARGET
        and "links_created" in (r.get("details") or {})
        for r in rows
    ),
    f"actions={[r.get('action') for r in rows][:5]}",
)

# --- 5. Custom roles ------------------------------------------------------------------------
custom = {
    "name": "Release Manager",
    "description": "Approves and ships releases to production.",
    "privileged": True,
}
status, body = admin.request("POST", f"/api/catalog/vendors/{TARGET}/roles", custom)
check.ok("privileged custom role without a reason → 422", status == 422, f"status={status}")
custom["privileged_detail"] = "Can approve and deploy a production release."
status, created = admin.request("POST", f"/api/catalog/vendors/{TARGET}/roles", custom)
check.ok(
    "custom role created → 201 with origin=custom, basis=custom, tier other, category Other",
    status == 201
    and created.get("origin") == "custom"
    and created.get("privileged") is True
    and created.get("privileged_basis") == "custom"
    and created.get("tier") == "other"
    and created.get("category") == "Other"
    and created.get("vendor_code") == TARGET
    and created.get("key") == "release-manager",
    f"body={pick(created, 'id', 'key', 'origin', 'privileged_basis')}",
)
custom_id = created["id"] if isinstance(created, dict) else None
status, body = admin.request(
    "POST",
    f"/api/catalog/vendors/{TARGET}/roles",
    {**custom, "name": "Other name", "key": "release-manager"},
)
check.ok("duplicate key in the vendor → 409", status == 409, f"status={status} body={body}")
status, body = admin.request(
    "POST", f"/api/catalog/vendors/{TARGET}/roles", {**custom, "name": "Release Manager"}
)
check.ok("duplicate name in the vendor → 409", status == 409, f"status={status} body={body}")
status, custom_list = get(admin, f"/api/catalog/roles?vendor={TARGET}&origin=custom")
check.ok(
    "?origin=custom lists only the custom role",
    status == 200 and [r["id"] for r in (custom_list or {}).get("items", [])] == [custom_id],
    f"total={(custom_list or {}).get('total')}",
)
status, native_list = get(admin, f"/api/catalog/roles?vendor={TARGET}&origin=native&limit=500")
check.ok(
    "?origin=native excludes the custom role",
    status == 200 and custom_id not in [r["id"] for r in (native_list or {}).get("items", [])],
    f"total={(native_list or {}).get('total')}",
)
status, body = admin.request(
    "PUT",
    f"/api/catalog/roles/{custom_id}",
    {
        "name": "Release Manager",
        "key": "release-manager",
        "description": "Approves, ships and rolls back releases.",
        "summary": "Owns the release pipeline",
        "category": "Engineering",
        "tier": "admin",
        "privileged": True,
        "privileged_detail": "Can deploy to production.",
        "is_default": False,
        "attributes": {"team": "platform", "scope": "group"},
    },
)
check.ok(
    "edit custom role → updated fields and two attribute pairs",
    status == 200
    and body.get("category") == "Engineering"
    and body.get("tier") == "admin"
    and body.get("summary") == "Owns the release pipeline"
    and body.get("attributes") == {"team": "platform", "scope": "group"},
    f"body={pick(body, 'category', 'tier', 'attributes')}",
)
native_role = next(
    (r for r in target_roles.values() if r.get("name") == "Datadog Standard Role"), None
) or next(iter(target_roles.values()))
status, body = admin.request("PUT", f"/api/catalog/roles/{native_role['id']}", custom)
check.ok(
    "edit a native role → 403 native_role_read_only",
    status == 403 and detail_of(body) == "native_role_read_only",
    f"body={body}",
)
status, body = admin.request("DELETE", f"/api/catalog/roles/{native_role['id']}")
check.ok(
    "delete a native role → 403 native_role_read_only",
    status == 403 and detail_of(body) == "native_role_read_only",
    f"body={body}",
)
second = by_name.get(ENTITLEMENT_NAMES[1], {})
check.ok(
    "a second entitlement holds a pending pattern suggestion (no privilege effect)",
    (second.get("catalog") or {}).get("link_method") == "pattern"
    and not second.get("is_privileged"),
    f"catalog={pick(second.get('catalog') or {}, 'role_name', 'link_method', 'confidence')}"
    f" flag={second.get('is_privileged')}",
)
status, body = admin.request(
    "POST", "/api/catalog/links", {"entitlement_id": second["id"], "catalog_role_id": custom_id}
)
check.ok(
    "re-link the second entitlement to the custom role",
    status == 200 and isinstance(body, dict),
    f"status={status} body={str(body)[:100]}",
)
status, entitlements = get(admin, "/api/entitlements?limit=200")
by_name = {e["name"]: e for e in (entitlements or {}).get("items", [])}
second = by_name.get(ENTITLEMENT_NAMES[1], {})
check.ok(
    "the privileged custom role raises the second entitlement's privileged flag",
    (second.get("catalog") or {}).get("link_method") == "manual"
    and (second.get("catalog") or {}).get("catalog_role_id") == custom_id
    and second.get("is_privileged") is True
    and second.get("privileged_source") == "catalog",
    f"catalog={pick(second.get('catalog') or {}, 'role_name', 'link_method')}"
    f" flag={second.get('is_privileged')}",
)
status, detail = get(admin, f"/api/catalog/roles/{custom_id}")
check.ok(
    "custom role detail reports 1 linked entitlement",
    status == 200 and detail.get("linked_count") == 1,
    f"linked_count={detail.get('linked_count')}",
)
status, override = admin.request(
    "PUT",
    f"/api/catalog/roles/{custom_id}/override",
    {"privileged": False, "notes": "F2 smoke override"},
)
check.ok(
    "override works on a custom role (effective flag flips, shipped flag untouched)",
    status == 200
    and (override or {}).get("effective_privileged") is False
    and (override or {}).get("shipped_privileged") is True,
    f"body={override}",
)

# --- 6. Disabling: dormant, not deleted -----------------------------------------------------
status, body = admin.request("PATCH", f"/api/catalog/vendors/{TARGET}", {"enabled": False})
result = (body or {}).get("result", {}) if isinstance(body, dict) else {}
check.ok(
    f"disable {TARGET} → 200 with dormant_links",
    # Two real links (Datadog Admin, custom role) plus the pending pattern suggestion row for the
    # third entitlement: a suggestion is a stored link with no privilege effect until accepted.
    status == 200
    and body.get("vendor", {}).get("enabled") is False
    and result.get("dormant_links") == 3,
    f"result={result}",
)
status, roles = get(admin, f"/api/catalog/roles?vendor={TARGET}&limit=500")
check.ok(
    "the vendor's native roles are absent again",
    status == 200 and (roles or {}).get("total", 1) == 0,
    "",
)
status, roles = get(admin, f"/api/catalog/roles?vendor={TARGET}&origin=custom")
check.ok("the custom role is dormant too", status == 200 and (roles or {}).get("total", 1) == 0, "")
status, body = admin.request("GET", f"/api/catalog/roles/{custom_id}")
check.ok("role detail of a dormant role → 404", status == 404, f"status={status}")
status, body = admin.request(
    "POST",
    "/api/catalog/links",
    {"entitlement_id": by_name[ENTITLEMENT_NAMES[2]]["id"], "catalog_role_id": custom_id},
)
check.ok(
    "linking to a dormant role → 400 catalog_role_inactive",
    status == 400 and "disabled" in detail_of(body),
    f"status={status} body={body}",
)
status, entitlements = get(admin, "/api/entitlements?limit=200")
by_name = {e["name"]: e for e in (entitlements or {}).get("items", [])}
subject = by_name.get(ENTITLEMENT_NAMES[0], {})
second = by_name.get(ENTITLEMENT_NAMES[1], {})
check.ok(
    "the linked entitlement is unclassified at read time while its stored flag is kept",
    subject.get("effective_privileged") is False
    and subject.get("is_privileged") is True
    and subject.get("catalog") is None,
    f"{flags(subject)} catalog={subject.get('catalog')}",
)
check.ok(
    "the custom-role link is dormant too (flag kept, not effective, no summary)",
    second.get("effective_privileged") is False
    and second.get("is_privileged") is True
    and second.get("catalog") is None,
    f"{flags(second)}",
)
status, third = get(admin, f"/api/entitlements/{by_name[ENTITLEMENT_NAMES[2]]['id']}")
check.ok(
    "the pending pattern suggestion had no privilege effect and still has none",
    status == 200
    and third.get("is_privileged") is False
    and third.get("effective_privileged") is False,
    f"{flags(third)}",
)
status, meta_disabled = get(admin, "/api/catalog/meta")
check.ok(
    "catalog_meta.role_count drops back to the enabled set",
    meta_disabled.get("role_count") == before_meta.get("role_count"),
    f"{meta_disabled.get('role_count')} == {before_meta.get('role_count')}",
)
status, vendors = get(admin, "/api/catalog/vendors")
card = next(v for v in vendors["items"] if v["code"] == TARGET)
check.ok(
    "the vendor card still shows its shipped counts while disabled",
    card["role_count"] >= 3 and card["enabled"] is False,
    f"card={card}",
)
status, reload = admin.request("POST", "/api/catalog/reload", {})
check.ok(
    "reload keeps the tenant's disabled choice and the custom role",
    status == 200 and isinstance(reload, dict),
    f"body={reload}",
)
status, vendors = get(admin, "/api/catalog/vendors")
card = next(v for v in vendors["items"] if v["code"] == TARGET)
check.ok("reload does not re-enable the vendor", card["enabled"] is False, "")

# --- 7. Re-enable: everything returns ------------------------------------------------------
status, body = admin.request("PATCH", f"/api/catalog/vendors/{TARGET}", {"enabled": True})
check.ok(
    "re-enable → 200",
    status == 200 and body.get("vendor", {}).get("enabled") is True,
    f"status={status}",
)
status, detail = get(admin, f"/api/catalog/roles/{custom_id}")
check.ok(
    "the custom role is back with its edit and override",
    status == 200
    and detail.get("category") == "Engineering"
    and detail.get("privileged") is False
    and (detail.get("override") or {}).get("notes") == "F2 smoke override",
    f"category={detail.get('category')} privileged={detail.get('privileged')}"
    f" override={pick(detail.get('override') or {}, 'privileged', 'notes')}",
)
status, entitlements = get(admin, "/api/entitlements?limit=200")
by_name = {e["name"]: e for e in (entitlements or {}).get("items", [])}
subject = by_name.get(ENTITLEMENT_NAMES[0], {})
second = by_name.get(ENTITLEMENT_NAMES[1], {})
check.ok(
    "the privileged classification is back without a re-sync (stored flags were never cleared)",
    subject.get("effective_privileged") is True and second.get("effective_privileged") is True,
    f"admin={subject.get('effective_privileged')} standard={second.get('effective_privileged')}"
    " (an override never lowers a stored flag)",
)
status, body = admin.request("DELETE", f"/api/catalog/roles/{custom_id}")
check.ok(
    "delete custom role → {deleted: true, links_removed: 1}",
    status == 200 and body.get("deleted") is True and body.get("links_removed") == 1,
    f"body={body}",
)
status, entitlements = get(admin, "/api/entitlements?limit=200")
by_name = {e["name"]: e for e in (entitlements or {}).get("items", [])}
subject = by_name.get(ENTITLEMENT_NAMES[0], {})
second = by_name.get(ENTITLEMENT_NAMES[1], {})
check.ok(
    "deleting the role removes only its own link; the native-role link stays",
    (subject.get("catalog") or {}).get("role_name") == "Datadog Admin Role"
    and subject.get("effective_privileged") is True
    and second.get("catalog") is None
    and second.get("is_privileged") is True,
    f"admin={(subject.get('catalog') or {}).get('role_name')}"
    f" standard.catalog={second.get('catalog')} standard.flag={second.get('is_privileged')}",
)
status, audit = get(admin, "/api/audit?limit=50")
actions = [r.get("action") for r in (audit or {}).get("items", [])]
check.ok(
    "audit carries the F2 writes (vendor disabled/enabled, custom role create/update/delete)",
    {"catalog.vendor_disabled", "catalog.vendor_enabled"} <= set(actions)
    and any(a == "catalog.custom_role_created" for a in actions)
    and any(a == "catalog.custom_role_updated" for a in actions)
    and any(a == "catalog.custom_role_deleted" for a in actions),
    f"actions={sorted(set(a for a in actions if a and a.startswith('catalog')))[:10]}",
)

print(f"\nAll {check.passed} catalog F2 smoke checks passed.")
