# Changelog

All notable changes to Simplified-IAM are documented here. Format follows
[Keep a Changelog](https://keepachangelog.com/), dates are ISO, versions semver.

## [Unreleased]

## [0.1.0] - 2026-12-23

Phase A — foundation, core domain, delimited-file sources, UI shell. The app is usable end to
end: log in, create a file source through the wizard, upload accounts, watch them correlate to
identities, browse identities and access, verify the audit chain.

### Added

**Backend**
- FastAPI application with lifespan: Alembic migrations run to head inside the startup event
  loop, bootstrap admin, background scheduler, SPA mount, `/api/health`, `/api/docs`.
- Core: pydantic-settings (`SIA_*` env aliases, empty-value handling, list parsing from CSV/JSON),
  bcrypt password hashing, JWT httpOnly cookie sessions, per-username+IP lockout, audit hash chain
  (`sha256(prev_hash + canonical_json)`) with `verify_chain`, first-run bootstrap + one-time setup.
- Domain models + Alembic initial migration: identities, identity profiles, data sources, source
  files, accounts, account↔entitlement junction, entitlements, sync runs, audit entries, access
  profiles, users.
- Delimited-file connector: CSV/TSV/TXT/XLSX, delimiter/encoding/header/skip-lines/comment-char,
  multi-value entitlement columns, column auto-detection, preview (first 20 mapped records),
  config validation, test-connection.
- Aggregation engine `apply_snapshot`: single transaction, entitlement/account upserts, junction
  replace per account, missing-account flagging, **deletion guard** that aborts before any write,
  identity upsert for authoritative sources via attribute mappings with transforms, stats.
- Correlation engine: ordered criteria, first match wins, case-insensitive default, unlinked-only
  candidates, manual link/unlink, per-source uncorrelated worklist.
- Sync service: `run_sync` lifecycle (pending → running → success/failed), stale-run cancellation,
  scheduler tick that picks up due sources, duplicate-run protection.
- Routers: auth, setup, dashboard, sources, source files (upload/preview/detect-columns), accounts,
  entitlements, syncs, identities, identity profiles, access profiles, audit (list/verify/export
  CSV), users, settings. RBAC on every route (admin / auditor / reviewer).
- Dashboard API: KPIs, sources by type, 30-day sync activity, latest runs, top entitlements by
  holders, recent audit.
- 114 backend tests: connectors with temp files, table-driven aggregation semantics, correlation,
  audit tamper detection, auth/lockout/setup, sources/uploads/guard, RBAC, sync + scheduler,
  startup migrations, settings parsing.

**Frontend**
- React 18 + TypeScript (strict) + Vite + Tailwind design system: Button, Card, Badge, Input,
  Select, Toggle, Modal, Drawer, DataTable (sort/search/pagination/skeleton/empty state), Tabs,
  Toast, Stat, error boundary, 404.
- App shell: collapsible sidebar (Overview / Identity / Sources / Access / Compliance / Admin),
  topbar with search stub, theme toggle (light/dark, persisted), user menu.
- Screens: Login, Setup, forced password change, Dashboard, Sources (cards/table), 5-step Source
  Wizard with column auto-detection and validation, Source detail (overview / accounts /
  correlation / sync / settings tabs), Identities + detail, Identity Profiles, Entitlements,
  Access Profiles, Audit (filters, verify, export), Users & Roles, Settings, Sync Runs,
  Uncorrelated Accounts, My Access.
- Typed API client (`credentials: include`, normalized errors); no `any` in the API layer.

**Infrastructure & tooling**
- Multi-stage `Dockerfile` (node build → `uv sync --frozen` → non-root python runtime serving the
  SPA on 8095) with healthcheck, `.dockerignore`.
- `docker-compose.yml`: `app` on 8095 with a `sia-data` volume; optional `postgres` profile.
- `.env.example` documenting every `SIA_*` setting.
- `scripts/smoke.py` + `smoke.sh`: end-to-end smoke (health, login, source create, upload, counts,
  correlation, audit verify, RBAC, cleanup) — 20 checks.
- `scripts/acceptance_evidence.py`: deletion guard (10% fails / 20% flags 3 inactive), correlation
  worklist, audit tamper via direct SQLite.
- `scripts/screenshots.py`: Playwright capture of 18 Phase A screens into `docs/screenshots/`.

**Documentation**
- README: features, Docker and local quick start, configuration table, screenshots.
- `docs/decisions.md`, `docs/admin-guide.md`.
- 18 screenshots under `docs/screenshots/`.

### Fixed
- `SIA_ENV` was silently ignored (the field used an explicit alias that bypassed the `SIA_`
  prefix), so every deployment ran as `dev`. It is now read correctly and covered by a regression
  test.
- `Settings.validate_secrets()` was never called: production could start with the well-known dev
  secret and no admin. It now runs in the lifespan after bootstrap and refuses to start, naming
  the missing settings.
- Alembic migrations now run inside the running event loop instead of at import time (fresh
  databases no longer fail on first boot).
- Empty environment values (`SIA_SECRET_KEY=`, `SIA_BOOTSTRAP_ADMIN_PASSWORD=`, list settings)
  are treated as "not set" instead of producing an unusable empty JWT key or a parse error —
  required for `docker compose` `${VAR:-}` interpolation.
- Source wizard step 2 no longer lets you continue without a sample file (the "has header"
  default previously satisfied the gate).
- `/change-password` no longer redirects to itself for users with `must_change_password`.

### Known limitations
- Lockout state is in-memory (single-process deployments).
- Demoting the last admin is not blocked (deleting them is).
- Container images are built locally; no published image or CI pipeline yet.
