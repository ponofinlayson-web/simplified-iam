# Simplified-IAM

**Open-source, self-hosted identity governance & administration — the simple alternative to
enterprise IGA.** Connect your directories, files, and APIs; correlate accounts to identities;
govern access with certifications and a tamper-evident audit trail.

> Clean-room project inspired by the concepts of SailPoint IdentityNow. No SailPoint code or
> assets. MIT licensed. [simplified-iam.com](https://simplified-iam.com)

## Why

Enterprise IGA is powerful but heavy: appliances, consultants, six-figure licenses. Most teams
need the core loop — **connect → correlate → govern** — in something they can run on a laptop or a
small server and actually read the source of. That is Simplified-IAM.

## Features

### Available in Phase A (v0.1.0)

- **Local authentication** — bcrypt passwords, httpOnly cookie sessions, lockout after repeated
  failures, forced password change on first login, one-time `/setup` or bootstrap admin from env.
- **Delimited-file sources** — CSV, TSV and XLSX uploads with delimiter/encoding/header/comment
  handling, column auto-detection, preview, column mapping and multi-value entitlement columns.
  Five-step source wizard (type → connection → mapping → correlation → review & test).
- **Aggregation** — upload or scheduled sync with run history and per-run stats; a **deletion
  guard** aborts the run before any write when too many accounts disappear; accounts absent from
  a snapshot are flagged inactive.
- **Correlation** — ordered attribute criteria (first match wins, case-insensitive by default)
  link accounts to identities; manual link/unlink; an uncorrelated-accounts worklist.
- **Identity profiles** — authoritative sources create identities through attribute mappings with
  transforms (lower/upper/trim) and profile priority.
- **Identities & access** — identity list/detail with accounts and access by source, lifecycle
  state, entitlements with a privileged toggle and holder counts, access profiles (bundles of
  entitlements from one source).
- **Audit chain** — every write is appended in the same transaction; `sha256(prev_hash +
  canonical_json)` makes the log tamper-evident. Verify and CSV export from the UI/API.
- **Dashboard** — identities / sources / accounts / uncorrelated / entitlements / privileged KPIs,
  30-day sync activity chart, latest runs, top entitlements, recent audit.
- **Admin** — users & roles (admin / auditor / reviewer) with RBAC on every route, runtime
  settings (session, lockout, scheduler, deletion guard).
- **LDAP / Active Directory** — connect a directory with a read-only service account (plain LDAP,
  StartTLS or LDAPS; CA bundle or system trust store, verification on by default) and aggregate
  users as accounts and groups as entitlements. Identity profiles can use the directory for
  **pass-through authentication**: users sign in with their directory password, the app resolves
  their DN with the service account and binds as them. The bootstrap admin always signs in
  locally.
- **UI** — React + Tailwind, light and dark themes, tables with sort/search/pagination, drawers,
  toasts, skeleton loading, empty states, 404 and error boundaries.

### Roadmap

- Microsoft Entra ID sync + OIDC SSO (Phase C)
- Generic REST / Web API sources (Phase D)
- Certification campaigns, access-request workflow, polish (Phase E)

## Quick start

### Docker (recommended)

```bash
git clone <repo-url> simplified-iam && cd simplified-iam
cp .env.example .env                  # optional — defaults work for a local trial
docker compose up -d --build
```

Open **http://localhost:8095**. On first boot with `SIA_ENV=dev` and no
`SIA_BOOTSTRAP_ADMIN_PASSWORD`, the app creates `admin` / `admin` and asks you to change the
password at first login. For anything beyond a local trial set a strong `SIA_SECRET_KEY` and
`SIA_BOOTSTRAP_ADMIN_PASSWORD` (or leave the password empty and create the admin through the
setup screen).

Postgres instead of SQLite:

```bash
SIA_DATABASE_URL=postgresql+asyncpg://sia:sia@db:5432/simplified_iam \
  docker compose --profile postgres up -d --build
```

With the demo LDAP directory (glauth; optional):

```bash
docker compose --profile directory up -d --build
./scripts/live_ldap_smoke.sh   # plain LDAP + LDAPS sync, then a PTA login as jdoe
```

The directory answers on `ldap://localhost:13890` and `ldaps://localhost:1636` on the host, and as
`ldap://directory:389` / `ldaps://directory:636` inside the compose network. Service account
`cn=svc-iam,ou=svc,dc=corp,dc=example,dc=com` / `iamsecret`; users `jdoe` etc. with password
`jdoepass`.

### Local development

Requirements: Python 3.12+ with [uv](https://docs.astral.sh/uv/), Node 20+.

```bash
# terminal 1 — API on http://localhost:8095 (serves the built SPA too)
cd backend && uv sync
uv run uvicorn app.main:app --reload --port 8095

# terminal 2 — Vite dev server on http://localhost:5173 (proxies /api → 8095)
cd frontend && npm install && npm run dev
```

Alembic migrations run automatically at startup. API docs: http://localhost:8095/api/docs.

### Verify

```bash
cd backend && uv run pytest -q            # backend test suite
cd frontend && npm run build              # tsc -b && vite build
./scripts/smoke.sh                        # end-to-end smoke against localhost:8095
python3 scripts/acceptance_evidence.py    # deletion guard, correlation, audit tamper proof
```

The smoke test needs a running instance and defaults to `admin` / `admin`; override with
`SIA_SMOKE_USERNAME` / `SIA_SMOKE_PASSWORD` if the password has been rotated.

## Configuration

All settings are environment variables prefixed `SIA_` (see [`.env.example`](.env.example)).

| Variable | Default | Purpose |
|---|---|---|
| `SIA_ENV` | `dev` | `dev` / `test` / `production`. Outside dev/test a strong `SIA_SECRET_KEY` is mandatory. |
| `SIA_SECRET_KEY` | dev default | Session-signing secret. `openssl rand -base64 48` |
| `SIA_BOOTSTRAP_ADMIN_USERNAME` | `admin` | First-run admin username. |
| `SIA_BOOTSTRAP_ADMIN_PASSWORD` | _unset_ | First-run admin password. Empty in dev → `admin` with forced change; empty elsewhere → use the setup screen. |
| `SIA_DATABASE_URL` | `sqlite+aiosqlite:///./data/simplified-iam.db` | SQLAlchemy async URL. Postgres: `postgresql+asyncpg://user:pass@host/db` |
| `SIA_SESSION_LIFETIME_MINUTES` | `720` | Cookie session lifetime. |
| `SIA_MAX_LOGIN_ATTEMPTS` | `5` | Failed attempts before lockout. |
| `SIA_LOCKOUT_DURATION_MINUTES` | `15` | Lockout window. |
| `SIA_SCHEDULER_ENABLED` | `true` | Background scheduler for sources with a sync interval. |
| `SIA_SCHEDULER_TICK_SECONDS` | `30` | Scheduler poll interval. |
| `SIA_DELETE_GUARD_PERCENT` | `10` | Default share of missing accounts that aborts a run. |
| `SIA_CORS_ORIGINS` | _empty_ | Comma-separated allowed origins (empty = no CORS middleware). |
| `SIA_TRUSTED_HOSTS` | _empty_ | Comma-separated allowed Host headers (empty = allow all). |
| `SIA_MAX_UPLOAD_MB` | `50` | Upload size limit. |
| `SIA_ALLOW_PRIVATE_URLS` | `false` | Allow loopback/private targets for Web API sources (SSRF guard). |
| `SIA_LDAP_ALLOW_PLAINTEXT` | `false` | Allow `ldap://` without StartTLS when `SIA_ENV=production`. Demo only. |
| `SIA_PTA_AUTO_PROVISION` | `true` | Create the app user row on first directory (PTA) login. |
| `SIA_PTA_DEFAULT_ROLE` | `reviewer` | Role given to an auto-provisioned PTA user. |

## Screenshots

Phase A screens live in [`docs/screenshots/`](docs/screenshots): login, dashboard (light and
dark), sources, every wizard step, source detail tabs, identities, identity detail, entitlements
and audit. Phase B adds the LDAP wizard (connection, StartTLS, accounts), the LDAP source card
and detail, the identity-profile auth editor and a directory (PTA) login:
`20-…` to `30-…` in the same directory, captured by `scripts/ldap_screenshots.py`.

| | |
|---|---|
| ![Login](docs/screenshots/01-login.png) | ![Dashboard](docs/screenshots/03-dashboard.png) |
| ![Wizard](docs/screenshots/08-wizard-step3-mapping.png) | ![Identities](docs/screenshots/15-identities.png) |
| ![LDAP wizard](docs/screenshots/21-ldap-wizard-connection.png) | ![PTA login](docs/screenshots/30-pta-login-jdoe-dashboard.png) |

## Documentation

- [Product specification](docs/SPEC.md) — domain model, features, architecture, API, security.
- [SailPoint IdentityNow research](docs/research/sailpoint-identitynow-research.md) — the domain
  study behind the design.
- [Admin guide](docs/admin-guide.md) — setup, first source, correlation, audit.
- [Decisions](docs/decisions.md) — notable choices with rationale.
- [Changelog](CHANGELOG.md)

## Status

v0.1.0 — Phase A complete: foundation, local auth, delimited-file sources, aggregation,
correlation, identities, entitlements, access profiles, audit chain, dashboard. See
[TASKS.md](TASKS.md) for the roadmap.

## License

MIT — see [LICENSE](LICENSE).
