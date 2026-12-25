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
- **Avoid the forced change on a dev box**: set `SIA_BOOTSTRAP_ADMIN_PASSWORD` (for example
  `admin` in `.env`; the demo overlays default it to `admin`). An operator-supplied password is
  never flagged for change.
- **Lost or rotated admin password**: `docker compose exec -e PYTHONPATH=/app app
  /app/.venv/bin/python -m app.reset_admin --password <new>` resets it directly in the database
  (no API call, no old password) and clears the forced-change flag; `--must-change` keeps it.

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

### Connect Microsoft Entra ID

Microsoft Entra ID (formerly Azure AD) is aggregated through Microsoft Graph with the
**client-credentials** flow, so no signed-in user is involved and the app registration needs
**application permissions** with admin consent.

1. **Entra admin center → Identity → Applications → App registrations → New registration**.
   Name it (for example `Simplified-IAM`), leave the redirect URI empty for now and register.
   Note the **Application (client) ID** and the **Directory (tenant) ID**.
2. **API permissions → Add a permission → Microsoft Graph → Application permissions**. Add:
   `User.Read.All`, `Group.Read.All`, `Directory.Read.All` and `AppRoleAssignment.Read.All`
   (the last is only needed when you aggregate app-role assignments). Then click
   **Grant admin consent** — client credentials silently return empty results without it.
3. **Certificates & secrets → New client secret**. Copy the **Value** immediately; Entra shows it
   once. It is stored write-only in Simplified-IAM and never returned by the API or written to
   the audit log.
4. **Sources → New source → Microsoft Entra ID**: enter the tenant id (or a verified domain
   such as `contoso.onmicrosoft.com`), the client id and the client secret. The authority defaults
   to `https://login.microsoftonline.com/{tenant}/v2.0` and Graph to
   `https://graph.microsoft.com/v1.0` — override both only for a test double. Both must be
   `https` and resolve to a public address; a private target is refused (see
   [Outbound URL guard](#outbound-url-guard-ssrf)).
5. **Options**: page size (default 100, max 999), whether to include groups and app roles, which
   `groupTypes` to keep (empty = every group type), and the `$select` list for users (must
   contain `id`). Memberships are read the cheap way round — `GET /groups/{id}/members` when
   there are fewer groups than users, `GET /users/{id}/memberOf` otherwise.
6. **Test configuration** fetches a token with the client credentials and reports the tenant it
   reached. **Create source** runs the first sync; later runs follow the sync interval.

Sync results: users become accounts (disabled Entra accounts land inactive), groups and app roles
become entitlements, and accounts are linked to identities by the profile's correlation rules.
Graph `429` responses are retried once, honouring `Retry-After`.

### Enable Microsoft sign-in (OIDC single sign-on)

Single sign-on uses the **authorization-code flow with PKCE** against the same tenant, so users
click **Sign in with Microsoft** instead of typing a password.

1. In the app registration from the previous section, add a **Web** redirect URI:
   `https://<your-host>/api/auth/entra/callback` (exactly — the callback compares the registered
   URI with the one sent in the token request).
2. Configure the environment (or `.env`) and restart:

   | Variable | Purpose |
   |---|---|
   | `SIA_ENTRA_OIDC_ENABLED` | `true` to show the Microsoft button and enable the flow; `false` is a kill switch that keeps the credentials but turns SSO off. |
   | `SIA_ENTRA_OIDC_TENANT_ID` | Tenant id or verified domain. |
   | `SIA_ENTRA_OIDC_CLIENT_ID` | Application (client) id. |
   | `SIA_ENTRA_OIDC_CLIENT_SECRET` | Client secret value (write-only). |
   | `SIA_ENTRA_OIDC_AUTHORITY` | Optional override, for a test double. |
   | `SIA_APP_BASE_URL` | External base URL, e.g. `https://iam.example.com`; used to build the redirect URI. |

   The tenant must be reachable on the public internet. A tenant, authority or Graph base that
   resolves to a loopback, private or link-local address (or any plain-`http` URL) is refused with
   a clear error: this is the SSRF guard, and `SIA_ALLOW_PRIVATE_URLS=true` is the documented
   escape hatch for a local demo only. It is never set for a real deployment.

3. **Identities → Profiles**: set the profile's **Auth mode** to *Microsoft Entra ID* so the
   identity is resolved from the OIDC claims. The sign-in still succeeds when the app user exists
   but the identity has no Entra profile — the username is matched against the identity's
   accounts.
4. **Claim mapping**: the ID token's `preferred_username` (falling back to `upn`, then the mail
   prefix) becomes the username; `given_name`/`family_name`/`name` fill the display name and
   `email` the e-mail address. A missing username claims fails closed (`no_identity`).
5. **Auto-provisioning**: `SIA_ENTRA_OIDC_AUTO_PROVISION=true` (the default) creates the app user
   row on first sign-in with role `SIA_ENTRA_OIDC_DEFAULT_ROLE` (`reviewer`). Set it to `false` to
   require a pre-existing user; unknown users then get `unknown_user` and are never created.

The flow is: `GET /api/auth/entra/login` issues a signed, httpOnly state cookie and redirects to
the tenant's authorize endpoint with `code_challenge=S256` and a nonce; the callback validates
`state`, exchanges the code with the PKCE verifier, fetches the JWKS and verifies the ID token's
signature, issuer, audience, expiry and nonce before a session cookie is issued. Failures redirect
to the SPA with a machine-readable error code (`state_mismatch`, `invalid_nonce`, `unknown_user`,
…); nothing about the tenant is revealed.

### Trying it with the mock tenant

```bash
docker compose -f docker-compose.yml -f compose.mock-entra.yml up -d --build
python3 scripts/live_entra_smoke.py     # Graph sync + full OIDC login as alice@contoso.example
```

The mock (`deploy/mock-entra/`) is a small FastAPI service on the compose network only — it is not
published on a host port and is never part of the default profile. It serves the v2.0 token,
discovery, JWKS and Graph endpoints with a key generated at startup, plus a stub consent page that
immediately approves `alice@contoso.example` (role `reviewer`). The overlay sets
`SIA_ENTRA_OIDC_*` for the app and `SIA_ALLOW_PRIVATE_URLS=true` (the mock is a private
compose-network address, which the guard would otherwise refuse); remove the overlay file from
the command to run with SSO off.

### Connect a Web API source

Any REST API that returns JSON can be a source: an HR SaaS, a ticketing system, a homegrown
app. No code is required — the wizard builds the configuration and the connector does the rest.
Everything the browser shows comes from the backend; the UI never calls the remote API itself.

**Auth matrix.** Pick one type in the wizard; the credential you type is write-only and is never
returned by the API.

| Type | What the connector sends | Fields |
| --- | --- | --- |
| `none` | nothing | — |
| `basic` | `Authorization: Basic base64(user:password)` | username, password |
| `bearer` | `Authorization: Bearer <token>` | token |
| `api_key` | the header you name, e.g. `X-API-Key: <key>` | header name, key |
| `oauth2_client_credentials` | `POST <token_url>` as a form (`client_id`, `client_secret`, `scope`), then `Authorization: Bearer <access_token>` until it expires | token URL, client ID, client secret, scope |

Extra static headers (one `Name: value` per line) are sent with every request. Never put the
credential there — use the auth fields so the secret stays encrypted.

**Records and mapping.** The response is read as JSON. *Record path* selects the array of
accounts inside it, using a dotted path where numeric indexes and bracket segments both work
(`data.items`, `result.0.users`, `$.data.items`). Leave it empty when the whole payload is the
array. Then map each target field to a path inside one record; **Native ID is required** and a
record without it is skipped and counted. *Auto-map common fields* fills `id`, `login`, `email`,
`name` and `enabled` for the common API shape.

**Entitlements.** Memberships always come from a field on each account record — either a list or
a string split on a separator (`roles: "admins|developers"`). Optionally also read a catalog
endpoint so each entitlement gets a display name and description; membership still comes from the
account field either way.

**Pagination recipes.**

| Type | Use when | The connector | Stop when |
| --- | --- | --- | --- |
| `none` | one request returns everything | sends it once | immediately |
| `limit_offset` | `?limit=100&offset=200` or `?per_page=100&page=2` | sets both params per page; the offset unit is records or 1-based pages | a page returns fewer than *page size* records, or is empty |
| `cursor` | the response carries an opaque cursor | reads `cursor_path` and sends it back as `cursor_param` | the cursor is missing or null |
| `next_link` | the response carries the next URL | follows it, absolute or relative | the link is missing |

**Test before you save.** The wizard's *Test configuration* sends one real request and shows the
status, latency and up to ten **mapped** rows, so you can confirm the field map before creating
anything. Two things are worth checking when the row count looks wrong:

- the *limit/offset parameter names must be the ones the API actually reads*. The connector stops
  on a short page, so an API that ignores your `limit` param returns one short page and the sync
  ends there. If you expected 45 accounts and got 20, this is almost always why.
- the *offset unit* decides whether the offset counts records (`offset=200`) or pages
  (`page=2`). Picking the wrong one usually returns the same page twice.

The base URL and every followed next link pass through the same outbound guard as every other
connector, so a private or loopback target is refused unless `SIA_ALLOW_PRIVATE_URLS=true`.

**Try it with the demo API.** The demo is a 45-user API on the compose network only (never
published on a host port, never in the default profile):

```bash
docker compose -f docker-compose.yml -f compose.demo-api.yml up -d --build
python3 scripts/live_webapi_smoke.py   # bearer + limit-offset, then a cursor-paged variant
```

In the wizard choose **Web API** and use these values:

| Field | Value |
| --- | --- |
| Base URL | `http://demo-api:8080` |
| Accounts endpoint | `/v1/users` |
| Authentication | Bearer token, `demo-bearer-token` (an `X-API-Key: demo-api-key` header also works) |
| Record path | `data.items` |
| Field map | `id`, `login`, `name`, `email`, `department.name`, `title`, `enabled` |
| Entitlements | account field `roles`, separator `|` |
| Pagination | limit + offset, limit param `per_page`, offset param `page`, unit **pages**, page size 20 |

The overlay sets `SIA_ALLOW_PRIVATE_URLS=true` because the demo is a private compose-network
address. Remove that file from the command and the guard refuses it — which is the production
behaviour you want.

### Outbound URL guard (SSRF)

Every URL the application dials on an administrator's behalf — an Entra authority, a Graph base,
the OIDC discovery document, a `jwks_uri` published by the provider, and a Web API base URL and
every next link it follows — passes through one guard before any request is sent:

- the scheme must be `http` or `https`, and plain `http` is refused unless private targets are
  allowed;
- every address the host resolves to must be globally routable — loopback, RFC 1918, link-local
  (including `169.254.169.254`, the cloud metadata endpoint), carrier-grade NAT `100.64.0.0/10`
  and IPv4-mapped IPv6 are all refused;
- a name with several records is refused if **any** of them is non-public, which closes the
  mixed-record rebinding trick;
- a host that does not resolve is refused rather than skipped.

A refused URL surfaces as a normal configuration error naming the setting (`authority`,
`graph_base`, `jwks_uri`), never as a stack trace. The client secret is never sent to a refused
target because the check runs before the token request. `SIA_ALLOW_PRIVATE_URLS=true` turns the
address check off; it exists for the local demo and must stay `false` in production.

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
- **Access profiles**: a named bundle of entitlements from a single source. The list shows how
  many identities hold each profile; open one to see its entitlements and holders, then **Assign**
  to grant the whole bundle to an identity (search by name, username or email) or **Remove** to
  take it away again. Both actions are audited (`access_profile.assign` / `.unassign`).
  Assignment is manual in v1 — it records who should have the bundle; it does not provision the
  connected system.
- **Identities**: list with source/state/search filters; detail shows accounts per source, access
  (entitlements + profiles) and the audit timeline.

## 6. Role catalog

Simplified-IAM ships a catalog of the built-in roles of Microsoft Entra ID (142 roles), Google
Workspace, Okta, GitHub and Slack (215 roles in total, version `2026.11.03-1`). Each role carries
the vendor's description, a category and tier, a source link and the date the entry was reviewed.
The catalog is **shipped data**: nothing calls a vendor site at runtime, and the only way it
changes is a data refresh (below) or an operator decision.

### Why a role is privileged

The **Privileged** flag is never a bare label. Hover it (or open the role) to see the basis:

| Basis | Meaning |
|---|---|
| `Rule` (`sensitive_action`) | One of the role's Entra actions matches the sensitive-action rule set. The detail names the matching action(s), e.g. `microsoft.directory/users/password/update`. The rule set itself is shown on the catalog page ("Sensitive-action rule") and served at `GET /api/catalog/rules`. |
| `Vendor` (`vendor_marked`) | The vendor's own description labels the role privileged/administrator (GitHub, Okta, Slack, Google Workspace — no action vocabulary exists). |
| `Curated` (`curated`) | No action matched, but the role grants broad access (Exchange, SharePoint, Intune, Teams, Dynamics 365, Power Platform, Windows 365, Domain Name Administrator). The vendor sentence is the rationale. |

**Access → Role Catalog** lists vendors as cards (role count, privileged count, review date) and
their roles in a table with search and *Privileged only* / *Tier* / *Vendor* filters. Click a role
for the full description, summary, the collapsible **Sensitive actions** table, the source link,
review date and the linked entitlements. Every signed-in role can read the catalog; the write
actions below are admin-only (an auditor gets HTTP 403).

### Overriding a role

Open a role and use **Override** (admin) to mark it privileged or not privileged for this tenant,
with a note. Overrides live in their own table — shipped data is never edited — and the UI shows
both values ("shipped: privileged · overridden"). Clear the override to return to the shipped
classification. An override changes how *future* links classify an entitlement; it never clears a
flag already set on an entitlement (the flag is raised, never lowered — see below).

### Linking entitlements to catalog roles

After each successful sync the catalog linker runs for that source and tries, per entitlement:

1. **Catalog key** (confidence 1.0) — the connector supplied one (Entra directory roles carry
   `microsoft-entra-id/<template id>`). Auto-links when *Auto-link* is on.
2. **Exact name** with the connector type's preferred vendor (1.0) — an Entra source prefers
   `microsoft-entra-id`. Auto-links under the same toggle.
3. **Naming patterns** you define (0.6) — see below. These are **suggestions only**.

A link does three things: raises `is_privileged` when the role is effectively privileged (**never
lowers** it), fills an empty entitlement description with `Per <Vendor> <Product>: …` plus the
source link, and records `attributes.catalog_role_key`. Every link, unlink and override is audited
(`catalog.link`, `.unlink`, `.override`, `.settings`, `.reload`, `.apply`).

To link by hand, open the entitlement (or the catalog role) and use **Link to catalog role**;
suggestions for that entitlement are ranked with their confidence and reason. **Unlink** removes
the link — the privileged flag stays, because a data refresh must not silently un-flag access.

### Naming patterns

**Access → Role Catalog → Admin** (admin) has a pattern editor per connector type (delimited file,
LDAP, Entra ID, Web API). A pattern is a case-insensitive regular expression whose **first capture
group is the catalog role name**. Example for LDAP groups:

```
^(?:AAD|Entra|EntraID|AzureAD)[-_ .](.+)$
```

A group `Entra-Global Reader` then suggests the *Global Reader* role. Matches are listed under
**Pending suggestions** with the pattern and confidence; **Preview** (`dry_run`) writes nothing,
**Apply** records them as pending, and each one is **Accept** (becomes a manual link with the
effects above) or **Dismiss** (remembered; the same suggestion does not come back on the next
sync). Nothing is ever auto-linked from a pattern.

### Refreshing or adding a vendor

The data lives in `backend/app/data/role_catalog/` (one JSON file per vendor plus
`sensitive-actions.json`); the schema, per-vendor source URLs with review dates, the licence rule
(verbatim text only where CC BY 4.0 permits, otherwise a summary with the source link) and the
full procedure are in its `README.md`. In short:

- **Entra**: download the permissions-reference page and run
  `python3 scripts/build_entra_catalog.py /tmp/permissions-reference.html` (the script writes
  `privileged: null`; the loader computes the flag from the rule set).
- **Other vendors**: edit the JSON by hand from the source page, bump `reviewed_at`.
- `cd backend && uv run pytest tests/test_role_catalog.py`, then **Reload catalog** on the admin
panel (or `POST /api/catalog/reload`) and read the diff (`created / updated / retired /
unchanged`). A refresh never deletes a role that is linked; missing roles are marked *retired*.

**Export CSV** downloads the effective view (vendor, product, role, key, category, tier,
privileged, effective privileged, basis, detail, default, retired, source URL) — admins and
auditors.

## 7. Audit

Every write is recorded with actor, action, entity, IP and before/after details, and hashed into a
chain (`sha256(prev_hash + canonical_json)`).

- **Audit Log** page: quick date ranges (24 h / 7 d / 30 d) plus action (type-ahead from the loaded
  rows), actor and entity-type filters; **Verify chain** shows the first bad row; **Export CSV**
  streams the log.
- API: `GET /api/audit`, `GET /api/audit/verify` → `{ok, checked, first_bad_id}`,
  `GET /api/audit/export`.
- Tampering with any row (even directly in the database) makes `/verify` fail from that row onward.

### Verifying the chain

The chain head is a single row claimed with a compare-and-swap before each insert, so concurrent
writers (two admins, the scheduler, several uvicorn workers) cannot fork it. To verify:

1. Open **Audit Log** and click **Verify chain**. A green banner reports how many entries were
   checked; a red one names the first bad row.
2. Or from the shell: `curl -b cookiejar -s http://localhost:8095/api/audit/verify` — expect
   `{"ok": true, ...}`.
3. If it ever reports `ok: false`, treat the log from `first_bad_id` onward as untrustworthy and
   restore from backup; do not "fix" rows in place.

### Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `verify` says `ok: false` after a restore | Rows restored without their head | Restore `audit_chain_head` from the same backup, or re-seed it from the last row's hash. |
| Reviewer does not see a campaign | The user is not linked to the campaign's reviewer identity | Users & Roles → edit the reviewer → pick the **Linked identity**; or change the campaign's reviewer. |
| A reviewer lands on My Reviews instead of the dashboard | By design — reviewers only see their own queue | Sign in as admin or auditor for the dashboard. |
| Campaign has fewer items than expected | Items only exist for access the identity *currently* holds; the short-page stop or the deletion guard may have skipped records | Check the source's last sync run and regenerate the campaign. |
| Revoke is rejected | A comment is mandatory for revocation | Enter a reason in the decision dialog. |

## 8. Users and roles

| Role | Capabilities |
|---|---|
| `admin` | Everything, including users, settings, source create/update/delete. |
| `auditor` | Read-only access to all data and the audit log; no writes. |
| `reviewer` | Own profile, **My Reviews** (campaigns assigned to their identity) and the campaigns list; no configuration. |

Users are managed on **Users & Roles** (admin). The list shows role badges, account status, the
must-change-password flag and the last sign-in; create or edit with the modal, set a new password,
toggle the account, and **link an identity** so a reviewer can be assigned campaigns. The last
admin cannot be deleted (HTTP 409). _Demotion of the last admin is not yet blocked — tracked for a
follow-up._

## 9. Run a certification campaign

A certification campaign asks a reviewer to confirm, item by item, that an identity still needs
each entitlement it holds. Revoked decisions are the evidence for removing access.

1. **Create** — **Campaigns → New campaign**. Give it a name, pick the scope (specific sources,
   entitlement types, or everything), choose the reviewer (search by name; they must have a linked
   identity) and a due date. The wizard shows a live estimate of how many review items the scope
   will produce before you save.
2. **Generate** — open the draft and click **Generate items** (or **Start**, which generates if the
   campaign is empty). One item is created per (identity, entitlement) pair the identity currently
   holds. Generation is idempotent: regenerating only touches *pending* items and never discards a
   decision.
3. **Start** — the campaign becomes **active** and appears in the reviewer's **My Reviews** queue
   (and in the bell in the top bar, with the pending count).
4. **Review** — the reviewer opens an item and chooses **Approve** or **Revoke**. A revoke needs a
   comment; the dialog will not let it through without one. Admins may decide items in any
   campaign; a reviewer only in campaigns assigned to them.
5. **Complete** — when the last pending item is decided the campaign completes automatically; an
   admin may also complete it early. **Cancel** closes a campaign without decisions (it can be
   reopened); a *completed* campaign cannot be reopened because its decisions are the audit record.
6. **Report** — the **Report** tab (or `GET /api/campaigns/{id}/export`) downloads a CSV with one
   row per item: campaign, identity, source, entitlement, decision, comment, decided at, decided by.
   The dashboard's **Campaign health** card tracks active campaigns, pending and overdue items and
   overall completion; **Upcoming due** lists the campaigns closest to their due date.

Every lifecycle action and every decision is audited (`campaign.create`, `.generate`, `.start`,
`.complete`, `.cancel`, `.reopen`, `campaign_decision.approved` / `.revoked`).

## 10. Email and notifications

Certification notifications are delivered by mail, so email must be configured before the first
campaign starts. Everything happens in **one modal**: **Settings → Email → Configure**.

### The modal

1. **Provider** — a list of presets that **pre-fill only**; nothing is locked and every field stays
   editable. The note under the list explains the vendor's requirement (for example "SMTP AUTH
   must be enabled for the mailbox") with a link to the vendor's current documentation.
2. **Connection** — host, port, connection security (**None**, **STARTTLS** or **implicit TLS**),
   authentication (**None**, **username + password** or **OAuth2 client credentials**). The
   password is **write-only**: the modal shows a "set" state, never the value. Choosing OAuth2
   reveals the tenant, client ID, client secret (also write-only), token URL (defaults to the
   Microsoft v2.0 endpoint) and scope.
3. **From / reply-to** — the address every notification is sent from and where replies go.
4. **Advanced** (collapsed by default) — TLS verification with a visible warning, an optional CA
   certificate (PEM), the HELO hostname, the timeout, extra headers and the **development sink**
   (queue without sending, marked `skipped` in the log).
5. **Notifications tab** — which events send mail and how many days before the due date a
   reminder goes out.

The footer has **Test connection** (a step-by-step result — DNS, connect, TLS/STARTTLS,
authentication, close — without sending anything), **Send test email** (asks for a recipient,
shows the Message-ID and links to the delivery log), **Save** and **Cancel**.

A configuration can also come from the **environment** (`SIA_SMTP_HOST`, `SIA_SMTP_PORT`,
`SIA_SMTP_SECURITY`, `SIA_SMTP_AUTH`, `SIA_SMTP_USERNAME`, `SIA_SMTP_PASSWORD`,
`SIA_SMTP_FROM_EMAIL`, `SIA_SMTP_FROM_NAME`, plus `SIA_SMTP_VERIFY_TLS` and
`SIA_SMTP_CA_PEM_FILE`). In that mode the modal is read-only with the note "Configured by the
environment; change the deployment to edit", but **Test connection** and **Send test email** still
work. Saving in the UI creates the database row and takes over. **Settings → Email → Configure →
Advanced → Reset to environment** (or `DELETE /api/email/settings`) deletes the row and hands
control back to the deployment.

### Presets

| Provider | Host | Port | Security | Authentication |
|---|---|---|---|---|
| Microsoft 365 / Exchange Online | `smtp.office365.com` | 587 | STARTTLS | password or OAuth2 client |
| Gmail | `smtp.gmail.com` | 587 | STARTTLS | password (app password) |
| Google Workspace SMTP relay | `smtp-relay.gmail.com` | 587 | STARTTLS | none or password |
| Amazon SES | `email-smtp.<region>.amazonaws.com` | 587 (or 465) | STARTTLS (or SSL) | password |
| SendGrid | `smtp.sendgrid.net` | 587 | STARTTLS | password (`apikey` / API key) |
| Mailgun | `smtp.mailgun.org` | 587 | STARTTLS | password |
| Postmark | `smtp.postmarkapp.com` | 587 | STARTTLS | password |
| Brevo | `smtp-relay.brevo.com` | 587 | STARTTLS | password |
| Zoho Mail | `smtp.zoho.com` (.eu / .in) | 465 | SSL | password |
| Yahoo / AOL | `smtp.mail.yahoo.com` | 465 | SSL | password (app password) |
| Self-hosted relay (Postfix, Exchange, LAN) | your relay | 25 / 587 / 465 | none / STARTTLS / SSL | none or password |
| Local development (Mailpit) | `mailpit` | 1025 | none | none |

Internal relay names and private IP addresses are allowed by design — a self-hosted IAM is
expected to talk to `mail.internal.corp`.

### OAuth2 client credentials for Microsoft 365

Microsoft is retiring basic authentication for SMTP, so a tenant that blocks it needs OAuth2. In
**Entra ID → App registrations**, register an application and add an **application permission**
for `smtp.send` under `Office 365 Exchange Online` (`https://outlook.office365.com/.default`),
then grant admin consent. Create a **client secret** and note the **directory (tenant) ID** and
the **application (client) ID**.

In the modal pick the **Microsoft 365** preset, set **Authentication** to **OAuth2 client
credentials**, and enter the tenant ID, client ID and client secret. The token URL defaults to
`https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token` and the scope to
`https://outlook.office365.com/.default`; only change them for a national cloud. The sender
address must be a mailbox in that tenant that the application is allowed to send from. The token
is cached in-process until 60 seconds before it expires, and the sender authenticates with
`AUTH XOAUTH2`.

### LAN relays, TLS and a private CA

A relay on the LAN usually presents a certificate signed by your own CA. Turn TLS verification
**off** only as a last resort — the modal warns and asks for confirmation — and prefer pasting
the CA certificate (PEM) into **Advanced → CA certificate**: verification then succeeds without
disabling the check. A self-signed relay certificate therefore works with verification on once
its CA is trusted.

### Troubleshooting by error code

Every delivery failure is normalised to one code with a plain-language sentence in the log:

| Code | Meaning | What to check |
|---|---|---|
| `dns` | the host did not resolve | hostname typo, DNS from the app container |
| `connect` | the TCP connection failed | port, firewall, relay listening |
| `tls` | the TLS handshake or verification failed | security mode, CA certificate, system clock |
| `auth` | the server rejected the credentials | username/password, app password, OAuth2 consent |
| `refused` | the server refused the recipient or the sender | relay allow-list, from address, sender permissions |
| `timeout` | the server did not answer in time | timeout setting, greylisting, slow relay |
| `protocol` | the server answered outside the SMTP contract | security mode mismatch (STARTTLS vs SSL) |
| `rejected` | the server rejected the message | content, size, policy |

A failed message is retried with exponential backoff (1, 5, 15, 60, 240 minutes) and marked
`failed` after six attempts. **Settings → Email → Delivery log** shows every message with its
status, attempts and last error; open one to read the text and HTML bodies and click **Resend**
after fixing the configuration.

## 11. Backups

SQLite: back up `data/simplified-iam.db` (volume `sia-data` in compose). Postgres: use `pg_dump`.
Uploaded source files are stored in the database, so a single backup covers everything.
