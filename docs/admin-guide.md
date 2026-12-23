# Admin guide

Short operational guide for Simplified-IAM Phase A (v0.1.0).

## 1. Setup

### First administrator

- With `SIA_ENV=dev` and no `SIA_BOOTSTRAP_ADMIN_PASSWORD`, the app creates **`admin` / `admin`**
  on first boot and forces a password change at first login.
- In any other environment either set `SIA_BOOTSTRAP_ADMIN_PASSWORD` (and optionally
  `SIA_BOOTSTRAP_ADMIN_USERNAME`) before the first start, **or** leave it empty and create the
  admin through the **Setup** screen (`/setup`) — it is available exactly once, while no user
  exists (`GET /api/setup/status` → `needs_setup: true`).

Check it from the command line:

```bash
curl -s http://localhost:8095/api/setup/status
curl -s -c /tmp/cj -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"admin"}' http://localhost:8095/api/auth/login
```

### Configuration

Copy `.env.example` to `.env` and restart. The full table is in the README; the essentials:

| Variable | Why |
|---|---|
| `SIA_SECRET_KEY` | Session signing. Required outside dev/test. `openssl rand -base64 48` |
| `SIA_BOOTSTRAP_ADMIN_PASSWORD` | First-run admin password (or leave empty → setup screen). |
| `SIA_DATABASE_URL` | SQLite default; `postgresql+asyncpg://…` for Postgres. |
| `SIA_DELETE_GUARD_PERCENT` | Default deletion guard for new sources (per-source override available). |
| `SIA_SCHEDULER_ENABLED` | Background sync for sources with an interval. |

Settings that can be changed at runtime without a restart (app name, session lifetime, login
attempts, lockout, scheduler, default guard) are on the **Settings** page (admin only); every
change is audited.

## 2. Your first source (the wizard)

1. **Sources → New source**. Choose *Delimited file* (other connector types arrive in later phases).
2. **Connection & file**: name the source, pick delimiter/encoding, toggle "first row is a header",
   and upload a sample CSV/TSV/XLSX. Columns are detected automatically. *Continue* stays disabled
   until a file has been analysed.
3. **Schema & mapping**: map file columns to account fields (native ID is required) and tick the
   columns that carry entitlements. Multi-valued cells are split on the separator you chose.
4. **Correlation**: add ordered rules `account attribute ↔ identity attribute`; the first matching
   rule links an account to an identity. Case-insensitive by default.
5. **Review & test**: confirm the summary, run **Test configuration**, set the deletion guard, and
   **Create source**. If a file was uploaded the first sync starts immediately.

A fresh fixture lives at `sample-data/employees.csv` (25 rows: id, name, email, manager,
department, title, location, groups).

## 3. Aggregation and the deletion guard

Each upload (or scheduled run) produces a **SyncRun** with stats: accounts seen/created/updated/
missing, entitlements created, identities created/updated, accounts linked.

- Accounts missing from the snapshot are flagged **inactive** (never deleted automatically).
- If the share of missing accounts exceeds the source's **deletion guard** (default 10%) the run
  **fails before any write** and the error explains the numbers. Raise the guard on the source
  settings if a large drop is expected.

```bash
# 22 of 25 rows at guard 10 → failed, nothing applied; at guard 20 → 3 inactive
python3 scripts/acceptance_evidence.py
```

## 4. Correlation

- Authoritative sources create **identities** through their identity profile (attribute mappings
  with `none`/`lower`/`upper`/`trim` transforms).
- Accounts from any source are linked to identities by the source's correlation rules; unlinked
  accounts appear in **Uncorrelated Accounts**.
- Link or unlink manually from the account row or source detail → Correlation tab
  (`POST /api/accounts/{id}/link|unlink`).

## 5. Entitlements, access profiles, identities

- **Entitlements**: per-source names, privileged flag, holder count; detail drawer lists holders.
- **Access profiles**: a named bundle of entitlements from a single source, with holder count.
- **Identities**: list with source/state/search filters; detail shows accounts per source, access
  (entitlements + profiles) and the audit timeline.

## 6. Audit

Every write is recorded with actor, action, entity, IP and before/after details, and hashed into a
chain (`sha256(prev_hash + canonical_json)`).

- **Audit Log** page: filter by action/actor/entity/date; **Verify chain** shows the first bad row;
  **Export CSV** streams the log.
- API: `GET /api/audit`, `GET /api/audit/verify` → `{ok, checked, first_bad_id}`,
  `GET /api/audit/export`.
- Tampering with any row (even directly in the database) makes `/verify` fail from that row onward.

## 7. Users and roles

| Role | Capabilities |
|---|---|
| `admin` | Everything, including users, settings, source create/update/delete. |
| `auditor` | Read-only access to all data and the audit log; no writes. |
| `reviewer` | Own profile and access view only (Phase A). |

Users are managed on **Users & Roles** (admin). The last admin cannot be deleted (HTTP 409).
_Demotion of the last admin is not yet blocked — tracked for a follow-up._

## 8. Backups

SQLite: back up `data/simplified-iam.db` (volume `sia-data` in compose). Postgres: use `pg_dump`.
Uploaded source files are stored in the database, so a single backup covers everything.
