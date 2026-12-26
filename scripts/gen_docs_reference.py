#!/usr/bin/env python3
"""Generate the documentation pages that must never drift from the code.

Emits, into ``docs/site/``:

- ``reference/env-vars.mdx`` — every ``Settings`` field (``backend/app/core/settings.py``) as
  ``SIA_<NAME>``, cross-checked with the variables ``.env.example`` documents.
- ``reference/screenshots.mdx`` — one row per file in ``docs/screenshots/`` with its caption
  (``docs/site/reference/screenshots.captions.json``). Every file must have a caption.
- ``reference/rbac.mdx`` — one row per API operation with the roles its dependencies require,
  read from the FastAPI application's dependency graph.
- ``openapi.json`` — the application's OpenAPI document (consumed by the REST API tab).

Run from the backend directory (its venv provides FastAPI/pydantic)::

    cd backend && uv run python ../scripts/gen_docs_reference.py [--check]

``--check`` regenerates into a temporary directory and exits 1 when any committed file differs.
``backend/tests/test_docs_reference.py`` runs the same functions so CI fails on drift.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import re
import sys
import tempfile
import typing
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "docs" / "site"
REF = SITE / "reference"
SHOTS_DIR = ROOT / "docs" / "screenshots"
CAPTIONS_FILE = REF / "screenshots.captions.json"
ENV_EXAMPLE = ROOT / ".env.example"

sys.path.insert(0, str(ROOT / "backend"))

# Description per Settings field. The generator fails when a field has no entry, so a new
# setting cannot ship undocumented. Grouped for the page; order inside a group is kept.
ENV_GROUPS: dict[str, list[tuple[str, str]]] = {
    "Core": [
        ("app_name", "Application name in the top bar, emails and the browser title."),
        (
            "env",
            "`dev`, `test` or anything else for production. Production requires "
            "`SIA_SECRET_KEY` and refuses insecure defaults.",
        ),
        (
            "database_url",
            "SQLAlchemy async URL. SQLite needs no service; Postgres uses "
            "`postgresql+asyncpg://…` (compose `--profile postgres`).",
        ),
        (
            "secret_key",
            "Session signing secret. **Required outside dev/test**; `openssl rand -base64 48`.",
        ),
        (
            "app_base_url",
            "External base URL of this instance; builds the default OIDC redirect URI "
            "and the links in emails.",
        ),
        (
            "frontend_dist",
            "Where the production image finds the built SPA (override only for a custom layout).",
        ),
    ],
    "First administrator": [
        ("bootstrap_admin_username", "Admin created on first boot while no user exists."),
        (
            "bootstrap_admin_password",
            "First-run admin password. Empty → the one-time **Setup** screen (`/setup`). "
            "A set password is never flagged for change.",
        ),
    ],
    "Sessions and login policy": [
        ("session_cookie", "Name of the httpOnly session cookie."),
        (
            "session_lifetime_minutes",
            "How long a sign-in lasts (12 h). Also editable on **Settings**.",
        ),
        (
            "max_login_attempts",
            "Failed attempts before lockout. Also editable on **Settings**.",
        ),
        ("lockout_duration_minutes", "Lockout length. Also editable on **Settings**."),
    ],
    "Aggregation": [
        (
            "scheduler_enabled",
            "Background scheduler: syncs sources that are due and pumps the mail outbox "
            "every tick.",
        ),
        ("scheduler_tick_seconds", "Interval between scheduler runs (30 s)."),
        (
            "delete_guard_percent",
            "Default deletion guard for new sources: abort a run when more than this share "
            "of accounts disappears. Per-source override on the source settings.",
        ),
        ("max_upload_mb", "Largest delimited-file upload a source accepts (MB)."),
    ],
    "LDAP / Active Directory": [
        ("ldap_timeout_seconds", "LDAP operation timeout."),
        ("ldap_connect_timeout_seconds", "TCP connect timeout for the directory."),
        ("ldap_max_pages", "Maximum pages read from one paged search."),
        (
            "ldap_allow_plaintext",
            "Allow plain `ldap://`. **Never in production** — use StartTLS or LDAPS.",
        ),
    ],
    "Pass-through authentication": [
        (
            "pta_auto_provision",
            "Create the app user row on a user's first successful directory login.",
        ),
        (
            "pta_default_role",
            "Role for a pass-through user created on first login (`reviewer`).",
        ),
    ],
    "HTTP connectors and OIDC": [
        (
            "http_timeout_seconds",
            "Timeout for Entra / Graph, Web API and OIDC token requests.",
        ),
        (
            "allow_private_urls",
            "Escape hatch for local demos: turns the outbound URL (SSRF) guard off. "
            "**Must stay `false` in production.**",
        ),
    ],
    "Outbound email (environment mode)": [
        (
            "smtp_enabled",
            "`true` to send from the environment configuration. With no email settings row "
            "and a host set, the UI shows it read-only.",
        ),
        ("smtp_host", "SMTP relay hostname (internal relay names are allowed)."),
        ("smtp_port", "SMTP port (25, 465, 587…)."),
        ("smtp_security", "`none`, `starttls` or `ssl` (implicit TLS)."),
        ("smtp_auth", "`none` or `password`."),
        ("smtp_username", "SMTP login."),
        ("smtp_password", "SMTP password (write-only; never returned by the API)."),
        ("smtp_from_email", "From address on every notification."),
        ("smtp_from_name", "From name on every notification."),
        (
            "smtp_verify_tls",
            "Verify the relay's certificate. Off only for a trusted self-signed relay — "
            "prefer `SIA_SMTP_CA_PEM_FILE`.",
        ),
        (
            "smtp_ca_pem_file",
            "Path to a PEM with a private CA so a LAN relay verifies with TLS checking on.",
        ),
    ],
    "Microsoft Entra ID single sign-on": [
        (
            "entra_oidc_enabled",
            "`true` shows **Sign in with Microsoft**; `false` is a kill switch that keeps "
            "the credentials; empty = on when tenant, client id and secret are present.",
        ),
        ("entra_oidc_tenant_id", "Tenant id or verified domain of the Entra tenant."),
        ("entra_oidc_client_id", "Application (client) id of the app registration."),
        ("entra_oidc_client_secret", "Client secret (write-only)."),
        (
            "entra_oidc_authority",
            "Optional authority override for a test double or national cloud. Default "
            "`https://login.microsoftonline.com/{tenant}/v2.0`.",
        ),
        (
            "entra_oidc_redirect_url",
            "Optional redirect URI override. Default `{app_base_url}/api/auth/entra/callback`.",
        ),
        (
            "entra_oidc_auto_provision",
            "Create the app user on first Microsoft sign-in (`true`).",
        ),
        (
            "entra_oidc_default_role",
            "Role for an auto-provisioned Microsoft user (`reviewer`).",
        ),
    ],
    "HTTP server": [
        (
            "cors_origins",
            "Comma-separated allowed origins; empty = no CORS (fine behind a reverse proxy).",
        ),
        ("trusted_hosts", "Comma-separated allowed Host headers; empty = allow all."),
    ],
}

# .env.example variables that are intentionally not Settings fields (compose / build only).
ENV_EXAMPLE_IGNORED: set[str] = set()

ROLE_LABELS: dict[tuple[str, ...], str] = {
    ("public",): "Public",
    ("any",): "Any signed-in user",
    ("admin", "auditor"): "Admin, Auditor",
    ("admin", "reviewer"): "Admin, Reviewer",
    ("admin",): "Admin",
}


def _env_var_name(field_name: str) -> str:
    return "SIA_" + field_name.upper()


def _py_type(annotation: Any) -> str:
    """A short human type: ``bool``, ``int``, ``list`` or ``X or empty`` for ``X | None``."""
    args = typing.get_args(annotation)
    if type(None) in args:  # X | None
        inner = [a for a in args if a is not type(None)]
        return f"{_py_type(inner[0]) if inner else '—'} or empty"
    if typing.get_origin(annotation) is list:
        return "list"
    return getattr(annotation, "__name__", None) or str(annotation)


def _default_text(field: Any) -> str:
    default = field.default
    if type(default).__name__.startswith("PydanticUndefined"):
        return "`[]`" if field.default_factory else "computed"
    if default is None:
        return "—"
    if isinstance(default, bool):
        return "`true`" if default else "`false`"
    if isinstance(default, list):
        return "`[]`" if not default else f"`{default}`"
    return f"`{default}`" if default != "" else "—"


def render_env_vars() -> str:
    from app.core.settings import Settings

    fields = Settings.model_fields
    described = {name for group in ENV_GROUPS.values() for name, _ in group}
    missing = sorted(set(fields) - described)
    if missing:
        raise SystemExit(f"Settings fields without a description in ENV_GROUPS: {missing}")
    stale = sorted(described - set(fields))
    if stale:
        raise SystemExit(f"ENV_GROUPS describes fields that no longer exist: {stale}")

    example_vars: dict[str, str] = {}
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^#?\s*(SIA_[A-Z0-9_]+)=(.*)$", line)
        if match:
            example_vars[match.group(1)] = match.group(2).strip()
    field_vars = {_env_var_name(n) for n in fields}
    example_only = sorted(set(example_vars) - field_vars - ENV_EXAMPLE_IGNORED)
    if example_only:
        raise SystemExit(f".env.example documents variables with no Settings field: {example_only}")

    out: list[str] = [
        "---",
        "title: Environment variables",
        "description: Every SIA_* variable Simplified-IAM reads, generated from the Settings "
        "class with its default and the .env.example value.",
        "icon: variable",
        "---",
        "",
        "<Info>",
        "  This page is generated by `scripts/gen_docs_reference.py` from the `Settings` class",
        "  (`backend/app/core/settings.py`). Do not edit it by hand — add the field, describe it",
        "  in the generator's `ENV_GROUPS`, run the script, and commit both.",
        "</Info>",
        "",
        "Every setting is an environment variable named `SIA_<FIELD>` (pydantic-settings",
        "`env_prefix`), read once at start-up. Settings that change without a restart live on",
        "the **Settings** page instead (session lifetime, login attempts, lockout, scheduler,",
        "default guard, email, routing). Copy `.env.example` to `.env`, adjust, restart.",
        "",
    ]
    for group, rows in ENV_GROUPS.items():
        out.append(f"## {group}")
        out.append("")
        # Two columns, not five: the long code tokens (names, URLs) squeezed the purpose column
        # to a few characters per line at the site's content width.
        out.append("| Variable | Type · default · `.env.example` — purpose |")
        out.append("|---|---|")
        for name, description in rows:
            field = fields[name]
            typ = _py_type(field.annotation)
            default = _default_text(field)
            example = example_vars.get(_env_var_name(name), "")
            cell = f"`{example}`" if example else ("—" if default == "—" else "(unset)")
            out.append(
                f"| `{_env_var_name(name)}` | {typ} · default {default} · `.env.example` {cell}. "
                f"{description} |"
            )
        out.append("")
    out += [
        "## Settings that are not environment variables",
        "",
        "These are stored in the database and edited in the UI. Every change is audited.",
        "",
        "| Setting | Where | Notes |",
        "|---|---|---|",
        "| App name, session lifetime, login attempts, lockout "
        "| **Settings → General / Authentication** | Runtime; `SIA_*` seeds the first boot. |",
        "| Background scheduler, default delete guard | **Settings → Aggregation** | Runtime. |",
        "| Email connection, presets, policies, templates "
        "| **Settings → Email → Configure** | A saved row takes over from `SIA_SMTP_*`; "
        "**Reset to environment** deletes it. |",
        "| Routing (remediation / approvals / fulfilment), default technician, "
        "max open per identity | **Settings → Routing** | Walked in order; first role that "
        "resolves wins. |",
        "| Identity precedence order | **Identities → Precedence** | Strict top-wins recompute. |",
        "| Enabled catalog vendors, custom roles, overrides, naming patterns "
        "| **Access → Role Catalog** | Shipped data is never edited. |",
        "",
    ]
    return "\n".join(out)


def load_captions() -> dict[str, str]:
    return json.loads(CAPTIONS_FILE.read_text(encoding="utf-8"))


def _shot_sort_key(name: str) -> tuple[int, str]:
    """Numeric order by the screenshot number (so 11 comes after 10, not after 100)."""
    head = name.split("-", 1)[0].rstrip("abcdefghijklmnopqrstuvwxyz")
    try:
        return (int(head), name)
    except ValueError:
        return (10_000, name)


def render_screenshots() -> str:
    captions = load_captions()
    files = sorted((p.name for p in SHOTS_DIR.glob("*.png")), key=_shot_sort_key)
    missing = sorted(set(files) - set(captions))
    if missing:
        raise SystemExit(f"Screenshots without a caption in {CAPTIONS_FILE.name}: {missing}")
    stale = sorted(set(captions) - set(files))
    if stale:
        raise SystemExit(f"Captions for files that no longer exist: {stale}")

    out: list[str] = [
        "---",
        "title: Screenshot index",
        "description: Every screenshot in docs/screenshots with the page and state it shows.",
        "icon: images",
        "---",
        "",
        "<Info>",
        "  Generated by `scripts/gen_docs_reference.py` from `docs/screenshots/` and",
        "  `docs/site/reference/screenshots.captions.json`. Captions live in that JSON file;",
        "  the generator refuses to run when a screenshot has no caption or a caption has no",
        "  file.",
        "</Info>",
        "",
        f"All {len(files)} screenshots were captured with Playwright at 1440 × 900 from the",
        "running demo stack (`scripts/*screenshots*.py`). The site copies them to",
        "`docs/site/images/` so every page can show them.",
        "",
        "| # | Screenshot | Shows |",
        "|---|---|---|",
    ]
    for name in files:
        out.append(f"| {name.split('-')[0]} | `{name}` | {captions[name]} |")
    out.append("")
    return "\n".join(out)


def _walk(dependant: Any):
    yield dependant
    for sub in dependant.dependencies:
        yield from _walk(sub)


def collect_rbac() -> list[tuple[str, str, str, str, str]]:
    """Return (method, path, summary, tag, roles) for every operation in the app."""
    from app.main import app

    rows: list[tuple[str, str, str, str, str]] = []
    for included in app.routes:
        if type(included).__name__ != "_IncludedRouter":
            continue
        for ctx in included.effective_candidates():
            roles: list[str] = []
            uses_current_user = False
            for dep in _walk(ctx.dependant):
                call = dep.call
                name = getattr(call, "__name__", "")
                if name == "dependency":  # the closure require_roles(*roles) returns
                    with contextlib.suppress(AttributeError, IndexError, TypeError):
                        roles.append(call.__closure__[0].cell_contents)  # type: ignore[union-attr]
                elif name == "get_current_user":
                    uses_current_user = True
            if roles:
                role_key = tuple(sorted({r for group in roles for r in group}))
            elif uses_current_user:
                role_key = ("any",)
            else:
                role_key = ("public",)
            tags = ctx.tags or ["(none)"]
            summary = (ctx.summary or "").strip()
            if not summary:
                # FastAPI derives the summary from the docstring's first line only when it
                # builds the OpenAPI document; these contexts keep the raw description.
                summary = (ctx.description or "").strip().split("\n", 1)[0].strip()
            summary = summary or ctx.endpoint.__name__.replace("_", " ")
            rows.append(
                (
                    ", ".join(sorted(ctx.methods or [])).upper(),
                    ctx.path,
                    summary,
                    tags[0],
                    ROLE_LABELS.get(role_key, ", ".join(role_key)),
                )
            )
    for route in app.routes:  # the health probe and any other plain APIRoute
        # include_in_schema=False routes (the SPA catch-all, registered only once the
        # frontend is built) stay out, exactly as they stay out of openapi.json.
        if type(route).__name__ == "APIRoute" and getattr(route, "include_in_schema", True):
            rows.append(
                (
                    ", ".join(sorted(route.methods or [])).upper(),
                    route.path,
                    "Liveness / readiness probe.",
                    "health",
                    "Public",
                )
            )
    seen: set[tuple[str, str]] = set()
    unique: list[tuple[str, str, str, str, str]] = []
    for row in rows:
        key = (row[0], row[1])
        if key in seen:
            continue
        seen.add(key)
        unique.append(row)
    return sorted(unique, key=lambda r: (r[3], r[1], r[0]))


def render_rbac() -> str:
    rows = collect_rbac()
    by_tag: dict[str, list[tuple[str, str, str, str, str]]] = defaultdict(list)
    for row in rows:
        by_tag[row[3]].append(row)

    out: list[str] = [
        "---",
        "title: API access by role",
        "description: Which role may call every API operation, generated from the FastAPI "
        "dependency graph.",
        "icon: shield-check",
        "---",
        "",
        "<Info>",
        "  Generated by `scripts/gen_docs_reference.py` from the application's dependency",
        "  graph. `require_roles(...)` dependencies are read from each route; do not edit "
        "this page.",
        "</Info>",
        "",
        "Three roles exist: **admin** (everything), **auditor** (read-only on all data and",
        "the audit log) and **reviewer** (own profile, own reviews, own requests and tasks).",
        "The frontend hides links a role cannot use, and **every** route enforces the same",
        "rule on the server — a hidden link is never the only protection.",
        "",
        "| Role | Meaning |",
        "|---|---|",
        "| **Public** | No session needed (login, setup, health). |",
        "| **Any signed-in user** | Needs a session; the handler narrows rows to the caller ",
        "(own requests, own reviews) or checks membership per item. |",
        "| **Admin, Auditor** | Read-only administration surfaces; a write inside them still ",
        "checks `admin` in the handler. |",
        "| **Admin, Reviewer** | Decisions (review items, remediation tasks) — the handler ",
        "refuses anyone who is not the assignee or an admin. |",
        "| **Admin** | Administration. |",
        "",
    ]
    for tag in sorted(by_tag):
        out.append(f"## `{tag}`")
        out.append("")
        out.append("| Method | Path | Operation | Role |")
        out.append("|---|---|---|---|")
        for method, path, summary, _tag, role in by_tag[tag]:
            out.append(f"| `{method}` | `{path}` | {summary} | {role} |")
        out.append("")
    return "\n".join(out)


def render_openapi() -> str:
    from app.main import app

    doc = app.openapi()
    # The app emits no `servers`; Mintlify's playground needs one to leave "simple mode". A
    # relative base lets a reader paste their own instance URL into the playground.
    doc["servers"] = [
        {
            "url": "http://localhost:8095",
            "description": "Local demo instance (replace with your own Simplified-IAM URL)",
        }
    ]
    return json.dumps(doc, indent=2, sort_keys=False) + "\n"


GENERATED = {
    "reference/env-vars.mdx": render_env_vars,
    "reference/screenshots.mdx": render_screenshots,
    "reference/rbac.mdx": render_rbac,
    "openapi.json": render_openapi,
}


def generate(target: Path, only: set[str] | None = None) -> dict[str, str]:
    """Write every generated file under ``target`` and return {relpath: content}."""
    results: dict[str, str] = {}
    for rel, fn in GENERATED.items():
        if only and rel not in only:
            continue
        content = fn()
        path = target / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        results[rel] = content
    return results


def _committed(rel: str) -> str | None:
    path = SITE / rel
    return path.read_text(encoding="utf-8") if path.exists() else None


def check() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        results = generate(Path(tmp))
    failures = [rel for rel, content in results.items() if _committed(rel) != content]
    if failures:
        print("DRIFT: regenerated files differ from the committed ones:")
        for rel in failures:
            print(f"  docs/site/{rel}")
        print("Run: cd backend && uv run python ../scripts/gen_docs_reference.py")
        return 1
    print(f"OK: {len(results)} generated files match the committed versions.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--check", action="store_true", help="compare with committed files")
    args = parser.parse_args()
    if args.check:
        return check()
    results = generate(SITE)
    for rel in results:
        print(f"wrote docs/site/{rel}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
