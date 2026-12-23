# Decisions

One line per notable choice, with rationale. Newest last.

- **SQLite by default, Postgres optional via `SIA_DATABASE_URL`.** Zero-config first run; the
  async SQLAlchemy URL is the only switch. SQLite enables `PRAGMA foreign_keys` on connect.
- **Alembic migrations run inside the FastAPI lifespan, on the running event loop** (not at import
  time and not via `asyncio.run`). A fresh install is usable without a manual `alembic upgrade`
  step, and the path is covered by `tests/test_startup_migrations.py`.
- **Uploaded files are stored in a `source_files` table (bytes + filename)** so "Sync now" can
  replay the last snapshot without the user re-uploading. A 50 MB cap keeps the row size sane.
- **Upload triggers a sync run synchronously and returns the run** (`202` with `status`/`stats`).
  Phase A files are small; the scheduler still exists for interval-based sources.
- **Deletion guard is evaluated before any write.** If missing/total exceeds
  `delete_guard_percent` the run is marked failed with a clear message and nothing changes —
  safer than partially applying a bad export.
- **Audit hash is `sha256(prev_hash + canonical_json(entry))` and the entry is written in the same
  transaction as the change.** A failed write leaves no orphan audit row; tampering any field (or
  the hash) breaks the chain from that row onward.
- **Secrets are write-only.** `SourceOut` exposes `has_secret: bool` only; connector secrets never
  appear in responses, logs, or audit details (`test_secret_is_write_only`,
  `test_audit_details_redact_secrets`).
- **Bootstrap admin in dev defaults to `admin`/`admin` with `must_change_password=true`.** It makes
  the first-run experience frictionless on a laptop while still forcing a rotation. Outside dev the
  password must come from env or the one-time `/api/setup` endpoint.
- **Empty env values are treated as "not set".** `docker compose` interpolates `${VAR:-}` to an
  empty string; without this a copied `.env` would produce an empty JWT key. Covered by
  `tests/test_settings.py`.
- **List settings accept empty / CSV / JSON** for the same reason — compose and `.env` files do not
  have a native list syntax.
- **Correlation criteria are evaluated in order, first match wins, only unlinked accounts are
  candidates.** Mirrors the SailPoint mental model and keeps re-runs idempotent.
- **Access profile entitlements must come from a single source.** Mixing sources makes holder
  computation ambiguous; enforced by `test_access_profile_requires_single_source`.
- **Lockout state is in-memory, keyed by username + IP.** Adequate for a single-process self-hosted
  app; documented as a known limit for multi-replica deployments.
- **SPA is served by FastAPI from `frontend/dist`** (same origin as `/api`), so there is a single
  container and no CORS in the default deployment. Vite dev server proxies `/api` to `8095`.
- **Docker image is multi-stage (node build → `uv sync` → slim runtime) and runs as a non-root
  user** with `/app/data` as a volume. `uv sync --frozen --no-dev` keeps the image reproducible.
- **Container names follow `<project>-<service>`** (`simplified-iam-app`, `simplified-iam-db`) to
  avoid clashing with other projects on a shared host.
- **Scripts live in `scripts/` and depend only on the standard library** (`smoke.py`,
  `acceptance_evidence.py`); only `screenshots.py` needs Playwright, which is intentionally not a
  project dependency.
- **Phase B ports**: the glauth directory will map host `13890 → 389` (not `1389`, which is taken by
  another project on the shared host) and be reachable in-network as `ldap://directory:389`.
