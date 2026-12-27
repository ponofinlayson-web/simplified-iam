# Simplified-IAM documentation site

The public documentation, built with [Mintlify](https://mintlify.com). Every page is MDX under
this folder; `docs.json` is the site configuration (theme, navigation, the REST API tab).

## Run it locally

```bash
npm i -g mint            # the official CLI (verified: mint 4.3.206)
cd docs/site
mint dev --port 3000
```

The preview listens on loopback only (`http://localhost:3000`; the CLI binds `::1` by default, so
use `localhost`, not `127.0.0.1`). Never publish a host port for it.

## Quality gates

```bash
cd docs/site
mint validate          # content + OpenAPI + a strict build; exits 0 when clean
mint broken-links      # zero broken links
mint a11y              # alt text on every image, theme colour contrast (WCAG AA)
```

A crawler proves the served site is whole (every page 200, every image loads, internal
engineering documents 404). It needs Playwright; `--output-dir` adds a full-page screenshot of
every page, outside the repository:

```bash
python scripts/check_docs_site.py http://localhost:3000 --dark --output-dir /tmp/docs-site-review
# -> pages=64 images=359 broken=0 ; /tmp/docs-site-review/*.png
```

## How pages map to features

| Navigation group | Pages | Source of truth |
|---|---|---|
| Introduction | what it is, concepts, feature tour, roadmap, licence | `README.md`, `docs/SPEC.md` |
| Roles | one page per role (administrator, reviewer/approver, requester, auditor) | routers' dependencies (`reference/rbac.mdx`) |
| Getting started | requirements, install, first boot, quickstart, configuration, upgrade, backup | compose files, `.env.example`, `Settings` |
| Sources and connectors | wizard, delimited file, LDAP/AD, Entra ID, Web API, SCIM 2.0, Google Workspace, HR feeds & presets, test & sync, troubleshooting | `backend/app/services/connectors/`, the wizard views |
| Identities | correlation, profiles (authoritative precedence), accounts & entitlements | `services/correlation`, identity views |
| Governance | access model, campaigns, reviewing, completion & overrides, remediation, access requests | `routers/campaigns.py`, `services/remediation`, `services/requests` |
| Role catalog | vendors & enablement, native roles, links, custom roles, access profiles | `backend/app/data/role_catalog/`, `routers/catalog.py` |
| Email and notifications | SMTP settings, templates, policies, delivery log | `routers/email.py`, `services/email/`, `services/notifications` |
| Administration | users & roles, settings, audit log, scheduler, security, troubleshooting | `routers/admin.py`, `core/audit.py`, `core/workers.py` |
| Reference | REST API (OpenAPI), environment variables, RBAC matrix, connector presets, screenshots index, changelog | **generated** — see below |
| Contributing | development setup, the gates, definition of done, reporting issues, editing this site | `AGENTS.md`, `pyproject.toml`, `package.json` |
| REST API | every operation, generated from `openapi.json` | the FastAPI app |

## Generated pages — never edit by hand

`scripts/gen_docs_reference.py` emits five files from the code:

| File | From |
|---|---|
| `reference/env-vars.mdx` | the `Settings` class (`backend/app/core/settings.py`) + `.env.example` |
| `reference/screenshots.mdx` | `docs/screenshots/` + `reference/screenshots.captions.json` |
| `reference/rbac.mdx` | the FastAPI dependency graph (`require_roles(...)` on every route) |
| `reference/connector-presets.mdx` | the shipped presets (`app.services.connector_presets.all_presets`, behind `GET /api/sources/presets`) |
| `openapi.json` | `app.openapi()` — feeds the REST API tab |

```bash
cd backend && uv run python ../scripts/gen_docs_reference.py          # regenerate
cd backend && uv run python ../scripts/gen_docs_reference.py --check  # CI: exit 1 on drift
```

The generator **fails** when a `Settings` field has no description in its `ENV_GROUPS`, or a
screenshot has no caption, so a new setting or screenshot cannot ship undocumented.
`backend/tests/test_docs_reference.py` runs the same check inside pytest; the `docs` job in
`.github/workflows/ci.yml` runs both.

## Adding a screenshot

1. Capture it with the walkthrough scripts (`scripts/*screenshots*.py`, Playwright, 1440 px wide
   and as tall as the page needs) into `docs/screenshots/`.
2. Copy it here with its **original name**: `cp docs/screenshots/NN-name.png docs/site/images/`.
3. **View the image**, then add a caption that describes what is *on* it to
   `reference/screenshots.captions.json` (keyed by file name). The generator refuses to run when
   a file has no caption or a caption has no file.
4. Regenerate (`gen_docs_reference.py`), reference it from a page inside a `<Frame>`, commit both.

## Internal documents are never published

`docs/briefs/`, `docs/research/`, `docs/adr/`, `docs/SPEC.md`, `docs/decisions.md`, `AGENTS.md`
and `TASKS.md` live **outside** this content root, so Mintlify cannot build them; `.mintignore`
(next to `docs.json`, gitignore syntax) additionally excludes them — ignored files are not
published, not searchable and not reachable by URL. `scripts/check_docs_site.py` asserts each of
those paths answers 404 from the dev server.

See [CONTRIBUTING.md](CONTRIBUTING.md) for the page template and the caption rules.
