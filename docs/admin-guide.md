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

1. **Sources → New source**. Choose *Delimited file* (LDAP / Active Directory is covered below;
   Entra ID and Web API arrive in later phases).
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

### Connecting an LDAP / Active Directory source

1. **Sources → New source → LDAP / Active Directory**.
2. **Connection**: pick the encryption first — *None (plain)* is refused in production, so use
   *StartTLS* (upgrade on port 389 before any password is sent) or *LDAPS* (TLS from the first
   byte, port 636). Enter the host, the **service account DN** and its **bind password** (required;
   anonymous binds are never sent), the **base DN** to search under, the scope, and the search
   filter. *Directory flavour* switches the default filter: Active Directory uses
   `(&(objectClass=person)(objectCategory=person))`, other directories use `(objectClass=person)`.
3. **Certificate**: for an internal CA paste the PEM (or pick the file). *Verify certificate* is on
   by default — leave it on; switching it off shows a warning and the same warning is written to
   the validate result and audit details.
4. **Accounts & entitlements**: choose the attribute that holds the login name (`sAMAccountName`
   for AD, `uid` for OpenLDAP), the membership attribute (`memberOf`), and optionally a **group
   base DN** so groups with no members are still listed as entitlements. The service account is
   excluded from aggregation by default.
5. **Review & test**: *Test configuration* binds with the service account and runs a one-entry
   search. **Create source** starts the first sync; later runs follow the source's sync interval,
   or **Sync now** from the source page.

### Letting users sign in with their directory password (PTA)

1. **Identities → Profiles → New profile** (or edit one): set **Auth mode** to *Directory*, pick the
   LDAP source as the **auth source**, and optionally override the **username attribute** (defaults
   to the source's account attribute).
2. The login form does not change. A user whose identity belongs to a Directory profile is
   authenticated by resolving their DN with the service account and then binding **as the user**;
   a wrong password gives the same generic error as an unknown user, and the usual lockout applies.
3. On the first successful directory login the app creates its own user row (role `reviewer` by
   default) so the session has a role. Set `SIA_PTA_AUTO_PROVISION=false` to require an existing
   user instead, and `SIA_PTA_DEFAULT_ROLE` to change the role.
4. The bootstrap `admin` account always signs in locally, even when every profile uses the
   directory — a misconfigured directory can never lock you out.

### Trying it with the demo directory

```bash
docker compose --profile directory up -d --build   # adds the glauth LDAP v3 server
./scripts/live_ldap_smoke.sh                       # plain LDAP + LDAPS sync, PTA login as jdoe
```

Host ports are `13890` (LDAP) and `1636` (LDAPS). Service account
`cn=svc-iam,ou=svc,dc=corp,dc=example,dc=com` / `iamsecret`; users `jdoe`, `asmith`, … with
password `jdoepass`. In the wizard use host `directory`, base DN `dc=corp,dc=example,dc=com`,
filter `(objectClass=posixAccount)` (glauth is POSIX-flavoured, so neither the Active Directory
nor the generic `person` default matches), account attribute `uid`, membership attribute
`memberOf`, and for LDAPS the CA from `deploy/glauth/directory-ca.pem`.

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
