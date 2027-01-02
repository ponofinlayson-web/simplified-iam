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
   URI with the one sent in the token request). The Settings page shows the effective redirect URI
   to register.
2. **Settings → Single sign-on**: enter the **Tenant ID**, **Application (client) ID** and
   **Client secret**, then **Test connection**. The test performs a real round-trip against the
   tenant: it fetches the OpenID discovery document and the signing keys, then probes the token
   endpoint with an intentionally-invalid code — `invalid_grant` means the client credentials were
   accepted, while `invalid_client` means the secret is wrong. Save the configuration and switch
   **Enable Microsoft Entra sign-in** on.

   The configuration is stored in the database (the client secret is encrypted at rest and
   write-only). The `SIA_ENTRA_OIDC_*` environment variables are only a **bootstrap fallback**:
   when no DB row has been saved the app uses them and the card shows "configured by environment"
   read-only; saving in the UI takes precedence from then on.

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
5. **Correlation**: the user and identity are each matched against the token's UPN and email,
   case-insensitively, so a tenant whose UPN differs from the email still resolves the user
   created from the directory sync (which keys the identity by UPN) or from an HR feed (which may
   key it by email).
6. **Auto-provisioning**: **Auto-provision users** (on by default) creates the app user row on
   first sign-in with the selected **Default role** (`reviewer`). Turn it off to require a
   pre-existing user; unknown users then get `unknown_user` and are never created.

The flow is: `GET /api/auth/entra/login` issues a signed, httpOnly state cookie and redirects to
the tenant's authorize endpoint with `code_challenge=S256` and a nonce; the callback validates
`state`, exchanges the code with the PKCE verifier, fetches the JWKS and verifies the ID token's
signature, issuer, audience, expiry and nonce before a session cookie is issued. Failures redirect
to the SPA with a machine-readable error code (`state_mismatch`, `invalid_nonce`, `unknown_user`,
…); nothing about the tenant is revealed.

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

### SCIM 2.0 sources

SCIM 2.0 (RFC 7644) is the standard provisioning API most identity providers publish. Simplified-IAM
reads it as a **source**: users, their groups and their enterprise attributes. The connector is
read-only — it never writes back, so it can be pointed at a production IdP without side effects.

**Obtaining a token from your identity provider.** The steps are the same everywhere; only the
button names differ between vendors. In the IdP's admin console, create an **enterprise application**
(or "app integration", "SAML/SCIM app") for the directory you want to read, enable **SCIM
provisioning** on its *Provisioning* tab, and let the IdP generate the **bearer token** / **secret
token** shown on that page — copy it once, it is not shown again. Note the **SCIM base URL**
(tenant URL / "SCIM 2.0 API endpoint") from the same page: it is the service root, and
Simplified-IAM appends `/Users` and `/Groups`, so if your IdP shows the full `/Users` URL, strip
that suffix. If your IdP does not issue long-lived SCIM tokens, choose **OAuth2 client
credentials** instead and create an API client with the SCIM read scope; or **Basic** for the
few IdPs that still support it. The account the token belongs to needs **read** access to users
and groups only.

In the wizard choose **SCIM 2.0**:

| Field | Value |
| --- | --- |
| SCIM base URL | the service root, e.g. `https://idp.example.com/scim/v2` (plain `http` is refused unless private targets are allowed) |
| Authentication | Bearer token (most IdPs), Basic, or OAuth2 client credentials |
| Page size | `startIndex`/`count` page size (default 100; a server may cap it, which is fine) |
| User filter | optional server-side filter, e.g. `userType eq "Employee"` |
| Group membership | **User's groups attribute** (default; reads each user's `groups[]`) or **Group's members** (reads each group's `members[]` — use this when your IdP leaves `groups[]` empty) |
| Entitlement prefix | `scim:group:` by default; change it only when two SCIM sources would otherwise produce the same names |
| Include inactive users | on (default): `active=false` users are kept and flagged inactive; off: they are excluded |

*Test configuration* fetches one user page and the groups and shows the counts; the preview rows on
the next step show the **mapped** account, including the enterprise extension (`department`,
`manager`, `employeeNumber`, `title`). A short page or an empty directory is not an error.

What you get: accounts with the SCIM attributes, one entitlement per group (`scim:group:<displayName>`)
and memberships. **SCIM groups are never marked privileged automatically** — the connector cannot
know which of them grant administrative rights. Mark the ones that do with an explicit
`is_privileged` override or a role-catalog link (section 6).

**Try it with the mock SCIM server.** `deploy/mock-scim` is a FastAPI SCIM server with 64 users in
8 groups (4 inactive, 2 without a work email, the enterprise extension) on the compose network
only — it publishes **no host port**:

```bash
docker compose --profile mock-scim -f docker-compose.yml -f compose.mock-scim.yml up -d --build
python3 scripts/live_scim_smoke.py   # run inside the app container (see the README)
```

Base URL `http://mock-scim:8080`, bearer token `mock-scim-token`, the overlay sets
`SIA_ALLOW_PRIVATE_URLS=true` for that private address.

### Google Workspace sources

Simplified-IAM reads the Google **Admin SDK Directory API** through a **service account** with
**domain-wide delegation**: the account belongs to a Google Cloud project, not to a person, and
it impersonates an admin so the read is attributable. It is read-only.

**Set up in Google Cloud** (steps only — the console's navigation changes often):

1. In a Google Cloud project, create a **service account** (IAM & Admin → Service Accounts).
2. Create a JSON **key** for it (Keys → Add key → Create new key → JSON) and keep the file.
3. In the Admin console (**Security → API controls → Domain-wide Delegation**), authorise the
   service account's **client ID** (the `client_id` in the key file) for these OAuth scopes:
   `https://www.googleapis.com/auth/admin.directory.user.readonly`,
   `https://www.googleapis.com/auth/admin.directory.group.readonly` and, if you sync admin roles,
   `https://www.googleapis.com/auth/admin.directory.rolemanagement.readonly`.
4. Decide the **subject**: the super-admin address the key impersonates (e.g. `admin@example.com`).
   The key itself must carry no admin rights — the impersonated subject does.

In the wizard choose **Google Workspace**:

| Field | Value |
| --- | --- |
| Service account key file (JSON) | the **whole** key file including `private_key`. Write-only: once saved it is shown as `•••• · N characters loaded` and never returned again |
| Subject email | the admin the key impersonates (required) |
| Domain | e.g. `example.com` — limits users/groups to one domain; leave empty for `my_customer` across all domains |
| Include suspended users | on (default): suspended users are kept and flagged inactive |
| Include archived users | off by default |
| Sync admin roles | on: reads `roles` + `roleAssignments` so roles become entitlements and privileged admins are classified |
| Page size | Directory API `maxResults` (default 500) |

*Test configuration* verifies the real chain: it builds the RS256 assertion, exchanges it for a
token, then lists one page of users, the groups and the roles — a wrong key, a wrong subject or
missing delegation fails here, before anything is saved. The token endpoint and Directory base
URL default to Google's and the form exposes no override (use them only through the API for a
recording proxy).

What you get: accounts with `primaryEmail`, name, `orgUnitPath`, department, title, location and
manager, plus the attributes later phases need — `lastLoginTime`, `suspended`, `isAdmin`,
`isDelegatedAdmin` and flattened `customSchemas.<Schema>.<field>` — persisted on the account and
available to an identity profile. Entitlements: `google:group:<email>` and `google:role:<name>`.
**Privileged accounts** = `isAdmin`, `isDelegatedAdmin`, or an assigned privileged role (the
super-admin role is built in). A sync never lowers a privileged flag — only an explicit override
can.

No live tenant was used for this connector: the shapes were validated against recorded fixtures
and a compose-network mock (`deploy/mock-google`, `compose.mock-google.yml`,
`scripts/live_google_smoke.py`).

### HR feeds and presets

The HR system is usually the **authoritative** source for who exists and who has left. The
quick-start builds that source for you from a **standard template**:

```
employee_id,work_email,first_name,last_name,manager_email,department,job_title,location,country,employment_status,hire_date,termination_date
```

(`docs/samples/hr-feed.csv` is a filled example.) In the wizard choose **Quick-start: HR feed
(standard template)**, upload the CSV (a sync reads the latest upload — there is no server-side path), review the mapping and
the **authoritative identity profile preview** (Department, Title, Location, Manager and Status
← `employment_status`), then save. The source is created **authoritative**, correlated on
`work_email`, with an identity profile in that order — so department, title, location and manager
on an identity come from HR and win over other sources.

**Leavers.** `employment_status` drives the identity's lifecycle on every sync and on a
precedence recompute:

| `employment_status` | Identity |
| --- | --- |
| `active`, `sabbatical`, `secondment`, `probation` | active |
| `leave`, `on_leave`, `parental leave`, … (anything containing *leave*) | active (`leave`) |
| `terminated`, `fired`, `dismissed` | **inactive**, lifecycle `terminated` |
| anything else (`retired`, `inactive`, …) | **inactive** |
| empty | untouched — a feed without the column cannot deactivate everybody |

A leaver keeps their accounts and history (campaigns, overrides and remediation tasks still see
them) but is inactive for new access. The leaver's **accounts** are not disabled by this
connector — disabling is the source system's job; Simplified-IAM only reflects it.

**Presets** are pre-filled **Web API** configurations, admin-only (`GET /api/sources/presets`):
**Workday RaaS (Custom Report)** (a JSON array at the top level, `Report_Entry` rows,
`limit_offset` paging with `limit` / 1-based `page`) and **SAP SuccessFactors (OData v2)** (rows
in `d.results`, next page in `d.__next`, the `odata_next_link` paging mode). A preset fills the
endpoint, the mapping and the paging —
**never credentials**: you still enter the username/password or OAuth2 client, and you should
adjust the base URL to your tenant. Both presets were validated against recorded fixtures, not a
live tenant, and a real tenant's report or entity may expose different field names — check the
preview rows before you trust a sync.

### Outbound URL guard (SSRF)

Every URL the application dials on an administrator's behalf — an Entra authority, a Graph base,
the OIDC discovery document, a `jwks_uri` published by the provider, a Web API base URL and
every next link it follows, a SCIM base URL and its OAuth2 token URL, and the Google token and
Directory endpoints — passes through one guard before any request is sent:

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

### Delta aggregation (directory sources)

A full re-sync reads every record from the directory on every run. Delta aggregation (the
**Delta aggregation** toggle on an Entra or LDAP source, and the **Mode** column on the Sync tab)
fetches only what changed since the previous run, so a re-sync of a large directory is much
faster and smaller.

- **Microsoft Entra ID** — on by default. The first sync is always a full snapshot and stores the
  Graph `@odata.deltaLink`; later syncs send that link to `/users/delta` and `/groups/delta` and
  receive only changed, added and removed objects. A removed object (an `@removed` tombstone)
  deactivates the account through the deletion guard — it is never hard-deleted.
- **LDAP / Active Directory** — off by default. When enabled, the connector uses the AD DirSync
  control when the server advertises it; otherwise it filters on `modifyTimestamp` (or `uSNChanged`
  on AD) since the last high-water mark, and still does a cheap read of every id so it can spot
  removed entries. Enable it only once you have confirmed your directory maintains those
  attributes; glauth (the demo directory) does **not** populate `modifyTimestamp`, so the live
  smoke proves the filter path against the bundled mock directory instead.
- **When delta helps** — the directory is large and each run changes only a small subset. It does
  not change what is applied: the changed subset is merged into the previous snapshot and the same
  aggregation / correlation / deletion-guard path runs, so a delta and a full sync produce the
  same result.
- **Force a full sync** — the source overview's delta card has a **Force full sync** action (and
  the API `POST /api/sources/{id}/delta/reset`) that clears the stored link / watermark, so the
  next run is a full snapshot. Editing the connector configuration or its secret does the same
  automatically, because a config change can change what the directory returns.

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

Simplified-IAM ships a catalog of the built-in roles of **twenty-four vendors** — Microsoft Entra ID
(142 roles), Google Workspace, Okta, GitHub, Slack, Atlassian, GitLab, Datadog, Zendesk, AWS
IAM job functions, Oracle Integration Cloud, Oracle EPM, Oracle Cloud Infrastructure (OCI) IAM,
Oracle Fusion Cloud Applications, Salesforce, ServiceNow, Snowflake, MongoDB Atlas, Confluent
Cloud, Databricks, Cloudflare, HubSpot, Zoom and Workday (379 roles in total). Five are enabled
on a fresh install (Entra ID, Google Workspace, Okta, GitHub, Slack: 215 roles); the other
nineteen are shipped disabled until an administrator enables them (below). Each role carries the vendor's description,
a category and tier, a source link and the date the entry was reviewed. The catalog is **shipped
data**: nothing calls a vendor site at runtime, and the only way it changes is a data refresh
(below) or an operator decision.

### Why a role is privileged

The **Privileged** flag is never a bare label. Hover it (or open the role) to see the basis:

| Basis | Meaning |
|---|---|
| `Rule` (`sensitive_action`) | One of the role's Entra actions matches the sensitive-action rule set. The detail names the matching action(s), e.g. `microsoft.directory/users/password/update`. The rule set itself is shown on the catalog page ("Sensitive-action rule") and served at `GET /api/catalog/rules`. |
| `Vendor` (`vendor_marked`) | The vendor's own description labels the role privileged/administrator (GitHub, Okta, Slack, Google Workspace — no action vocabulary exists). |
| `Curated` (`curated`) | No action matched, but the role grants broad access (Exchange, SharePoint, Intune, Teams, Dynamics 365, Power Platform, Windows 365, Domain Name Administrator). The vendor sentence is the rationale. |
| `Custom` (`custom`) | A tenant-defined role (below). The administrator's *Why is this privileged?* text is the detail; it is required when the role is marked privileged. |

**Access → Role Catalog** lists enabled vendors as cards (role count, privileged count, review
date) and their roles in a table with search and *Privileged only* / *Tier* / *Vendor* filters.
The header reads `Catalog v · N roles (enabled) · P privileged`. Click a role for the full
description, summary, the collapsible **Sensitive actions** table, the source link, review date
and the linked entitlements. Every signed-in role can read the catalog; the write actions below
are admin-only (an auditor gets HTTP 403).

### Enable and disable vendors

Only an **enabled** vendor is part of the environment: its roles are listed, suggested, linked and
used for privileged classification. A disabled vendor's roles are absent from every one of those
surfaces, from the dashboard KPI and from the CSV export. Disabling never deletes anything —
links, overrides and custom roles stay in the database and return unchanged when the vendor is
enabled again.

- **Enable**: the **Available vendors** card lists the vendors that ship disabled (vendor ·
  product, `N roles · M privileged`, documentation link). **Enable** opens a confirmation
  ("Enabling this imports its N native roles into your catalog (M flagged privileged)…");
  **Enable & import native roles** adds the roles, runs the naming-pattern suggestions for that
  vendor so links can be made at once, refreshes the counts and writes `catalog.vendor_enabled`
  to the audit trail. The vendor then appears as an enabled card and can filter the role list.
- **Disable**: every enabled card has a small **Disable** action. The confirmation states how many
  roles leave the catalog and that existing links and overrides are kept. Entitlements whose
  privileged flag rested only on a role of this vendor keep the stored flag but are shown as
  **not effective** (amber *dormant* badge) until the vendor is enabled again — no re-sync is
  needed in either direction. The audit entry `catalog.vendor_disabled` records the number of
  dormant links.
- Non-administrators see the state and the hint "Administrators enable vendors"; the buttons are
  hidden. The tenant's choice survives every catalog reload; a vendor that ships for the first
  time takes its `enabled_by_default` from the data file.

### Custom roles

Inside an **enabled** vendor, administrators can define roles the vendor does not ship — an
internal "Release Manager", a bundled access package — with the same attributes native roles have.
**Add custom role** on a vendor card opens *Add custom role to {Vendor}*: Name, Key (a slug
generated from the name, editable, unique per vendor), Description, Summary, Category, Tier
(Tier 0 owner / Tier 1 admin / Tier 2 member / Other), **Privileged** with a mandatory *Why is
this privileged?* when on, Default role, Source URL (optional) and **Attributes** as key/value
rows.

Custom roles carry a violet **Custom** badge in the list and the drawer, with **Edit** (the same
modal) and **Delete** (a confirmation that shows how many entitlements are linked; their
privileged flag is kept). Shipped roles say "Shipped with the app — only the privileged override
is editable" and refuse edits and deletes (HTTP 403 `native_role_read_only`). A catalog refresh
never overwrites or retires a custom role; disabling the vendor keeps it dormant with the rest.
The audit trail records `catalog.custom_role_created / _updated / _deleted`.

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
`sensitive-actions.json`; the loader discovers every `*.json` file, so adding a vendor is adding a
file — set `enabled_by_default` to `false` for a vendor that should ship disabled); the schema,
per-vendor source URLs with review dates, the licence rule (verbatim text only where CC BY 4.0
permits, otherwise a summary with the source link) and the full procedure are in its `README.md`.
In short:

- **Entra**: download the permissions-reference page and run
  `python3 scripts/build_entra_catalog.py /tmp/permissions-reference.html` (the script writes
  `privileged: null`; the loader computes the flag from the rule set).
- **Other vendors**: edit the JSON by hand from the source page, bump `reviewed_at`.
- `cd backend && uv run pytest tests/test_role_catalog.py`, then **Reload catalog** on the admin
panel (or `POST /api/catalog/reload`) and read the diff (`created / updated / retired /
unchanged`). A refresh never deletes a role that is linked; missing roles are marked *retired*.
It never touches a tenant's enabled/disabled choice or a custom role, and it keeps upserting the
shipped data of disabled vendors too, so enabling one is instant and its data stays current.

**Export CSV** downloads the effective view (vendor, product, role, key, origin, category, tier,
privileged, effective privileged, basis, detail, default, retired, source URL) — admins and
auditors. Disabled vendors are excluded.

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
   identity) and a due date. **Revokes go to** starts from the default remediation route (Settings →
   Routing) and can be changed for this campaign only — add roles, reorder them, and pick the
   identity behind *Other*. **Allow self-review** starts from the routing default (off); with it
   off, "Reviewers cannot certify their own access unless an administrator approves an override".
   The wizard shows a live estimate of how many review items the scope will produce before you
   save.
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

### Certifications: independence, overrides and reassignment

**A reviewer never certifies their own access.** The rule applies to everybody, including
administrators, and is enforced when a decision is saved:

- **At generation**, an item about the reviewer themselves is **auto-reassigned to the reviewer's
  line manager** (from the Identities data — §5). The item records who it was reassigned from
  and why (`reassigned_from_identity_id`, `reassignment_reason`); the manager finds it in
  **My Reviews**.
- **When the reviewer has no manager**, the item is generated **locked** (`self_review_locked =
  true`). The campaign page shows a **locked** banner instead of the decision buttons.
- **Deciding a locked item is refused** — `403 self_review_requires_override` — for the reviewer
  and for an administrator who is the person under review.
- **Override**: the reviewer clicks **Request override**, giving a reason. The request goes to the
  **Approvals** tab (administrators only, also linked from the bell). Another administrator —
  never the person the access belongs to, not even as admin — approves or rejects it with a note.
  An approved override unlocks the item; the decision that follows carries `override_id` so the
  report shows the exception. Every step is audited (`override.request`, `override.decide`).
- A campaign created with **Allow self-review** (the create modal's switch, or API
  `allow_self_review: true`; the switch starts from the routing default) turns the rule off for
  that campaign; the campaign record keeps the flag.

**Reassignment** moves a pending review to someone else: **Manager** (of the person under
review), **Technician** (of the item's source), **Source owner**, or **Other** (pick an identity —
no free-text). Open the item → **Reassign**, pick a role, give a **reason** (required), confirm.

- The target must not be the person under review (`400`), and the person must exist for the role
  (`400` when the source has no technician, for instance).
- Only the current assignee or an administrator can reassign (`403` otherwise).
- The new assignee gets an in-app notification and an email (**Review reassigned to you**) with a
  link to the item; the item keeps `reassigned_from_identity_id` and the reason; the audit row is
  `review.reassign`. **My Reviews** counts move to the new assignee.
- Several items can be reassigned in one call (`POST /api/reviews/reassign` with `item_ids`, or
  `POST /api/campaigns/{id}/items/reassign`, which refuses an item from another campaign with
  `404`).

### Remediation tasks

A **revoke** is a decision, not a change. Simplified-IAM never writes back to a source; instead
every revoke opens a **remediation task** for the person who can remove the access.

**Who gets the task.** The campaign's **revoke route** (default `technician → source owner →
administrator`, configurable in **Settings → Routing**) is walked in order for the item's source,
skipping the person under review and anybody already at **Max open per identity**. The role that
resolved is stored on the task (`route_used`) together with the technician/owner identity and
every skipped role with its reason (`is the person under review`, `already has the maximum open
tasks`, `no technician`…). `POST /api/remediation/backfill` opens tasks for older revokes that
have none (idempotent).

**States.**

| State | Meaning |
|---|---|
| `open` | waiting for the technician; reminders follow the **Remediation task open** policy |
| `done` | the technician marked it done with a note |
| `detected` | the task was open and the next **sync** of the source no longer holds the access — closed automatically as verified |
| `cancelled` | an administrator closed it with a note |

**Verification without write-back.** At the end of every sync of a source, open and done tasks
for that source are checked against the accounts just loaded:

- access gone → the task becomes `detected` (if open) or stays `done` with `verification =
  removed`; the assignee is told (**Verified: … was removed**).
- access still held → a `done` task is flagged `verification = still_present` and the assignee
  gets **Still present: …** so the account can be checked again.

The task carries the review evidence: the reviewer's comment (`decided_comment`), who decided and
when, the accounts holding the entitlement, the assignee, every note and timestamp. The
technician opens it from the email link or **My tasks**, and marks it **done**; the person whose
access it is cannot (403). Tasks can be reassigned with a reason (audit `remediation.reassign`;
a target who is already at the open-task limit is refused with `400 assignee_at_capacity`) and
cancelled by an administrator. **Remediation** (admin) lists and filters all tasks with
counts by state; the dashboard shows open / overdue / verified; **Export CSV** writes one row per
task (`id, status, kind, identity, source, entitlement, entitlement_type, accounts, assignee,
route, decided_by, decided_at, decided_comment, done_by, done_at, done_note, detected_at,
verification, campaign, opened_at`).

### Authoritative precedence

When several sources are **authoritative** for identities, their **order** breaks ties. The rule
is strict: **the top authoritative source that has the identity supplies *all* identity
attributes** (display name, email, department, manager, …). Lower authoritative sources are not
merged field by field — that would make an attribute's origin depend on which field was empty
where, which is not auditable.

1. Open **Identities → Precedence** (admins only; the API is `GET /api/identities/precedence`).
2. Drag the sources into the wanted order (or use the arrow buttons). The modal shows an
   **impact preview** live (`POST /api/identities/precedence/preview`): how many identities
   change their attribute source, how many managers change, and the list of value changes.
3. **Apply order** (`PUT /api/identities/precedence`) saves the order and recomputes every
   affected identity in the same step; the response reports `identities`,
   `attribute_source_changed`, `manager_changed` and `value_changes`. **Recompute** reruns the
   recompute without changing the order.
4. Verify: open an affected identity — the **provenance** card shows which source supplied each
   attribute, and the **Manager** column / detail reflects the top source. The audit row is
   `identity.precedence_update`.

Non-authoritative sources are listed separately in the modal and never take part. A manager set
**by hand** in the Identities modal is **locked** (`manager_locked`): the recompute leaves it
alone until you **unlock** it, which hands the manager back to the authoritative source.

### Access requests

A user asks for a **requestable** access profile — for themselves, or (with **Allow on behalf**)
a manager for one of their reports; an admin for anybody. The request is approved by a route of
independent people, and once approved a **grant task** puts the access in place and verifies it.

**Routes.** Each access profile carries its own **Approval route** (Access profiles → edit →
*Approval route*): an ordered list of roles — `manager` (of the recipient), `source_owner` (of the
profile's source), `technician`, `administrator` (any administrator), `other` (one identity picked
in the form). A profile with no route uses the **default approval route** in Settings → Routing
(`manager → source owner`). One approval row is created per role **in parallel**, so a three-role
route needs three decisions and nobody waits on somebody else's step. Privileged profiles never
accept the empty route — privileged access always needs an approver (400). A role that resolves
to **nobody** (no manager, or a source whose *Owner* / *Technician* is set to **None** in Source →
settings) is skipped and the routing preview says why; when *no* role resolved, one
**administrator** row is created instead.

**Who is excluded.** The **recipient** and the **requester** are removed from every role before
the rows are created: a manager who requests access for their own report is not silently skipped
— their row is created **locked** with the reason *"self-approval: needs an override"* and a
**self-approval override** is opened for the administrators; the request waits as *waiting for
override* (`pending_override`). An admin's **Approve** unlocks the row (that person may now
decide; the decision carries the `override_id`); **Reject** skips the row and, with **Fallback
to admins** on, an administrator row takes over — otherwise the request is rejected. Nobody
requests or decides an override for themselves (403), and an admin cannot approve their own
override either. A locked row can alternatively be **reassigned** to somebody else.

**Decisions.** An approver sees a card under **Approvals** with the profile's entitlements
(privileged / catalog badges), the requester's justification and the comment thread; **Approve**
or **Reject** (a rejection needs a comment). Any rejection rejects the request (the other open
rows are skipped); when no row is left, the request is **approved**.

**Grant tasks.** Approval opens a remediation task of kind **grant** for the technician (fallback:
an administrator — also when the technician is the recipient, because the recipient never grants
their own access). Its page shows **What to grant** — a checklist of the profile's entitlements
with the requester's justification — and **Mark access granted** unlocks once every entitlement is
ticked. Closing the task marks the request `fulfilled`. The next **sync also detects** the grant:
when the recipient holds *every* entitlement of the profile, the task closes as `detected`; a
partial hold leaves it open. An admin may cancel the task, which cancels the request.

**Reminders.** Approvers and the grant assignee get the first notice by mail and in the bell, and
repeats through the policies `access_request_approval_pending` (every 2 days) and
`access_request_fulfilment_pending` (every 2 days); a profile may carry its own reminder override.
The reminder stops on decision, fulfilment or cancel. The recipient gets one-off mails for
approved / rejected / cancelled / fulfilled, every mail with a deep link.

**Cancel, duplicates, caps.** The recipient or the requester cancels while the request is open; an
admin until fulfilled. Open approvals are skipped, overrides closed and the grant task cancelled.
One *open* request per person and profile (`409 duplicate_open_request`), a profile the person
already holds (`409 already_has_access`), and **Max open per identity** (default 5) caps the open
requests per person. **Require justification** makes the field mandatory; a privileged profile
always requires it.

**Where to look.** *My requests* (your own requests with the step bar and the fulfilment box),
**Approvals** (your cards; admins get the tabs *All pending*, *Overrides* and *Locked*), the admin
**Access requests** page (KPI chips, filters, a drawer with approvals / overrides / comments /
timeline, decide / reassign / cancel, CSV export). Identity detail lists the person's requests.

### Multi-stage campaigns

A campaign can route each review item through **ordered stages** instead of a single reviewer:
**manager → entitlement owner → source owner**. Add stages while creating (or editing) a draft
campaign — each stage is a kind, and the reviewer for an item is resolved when the item reaches
the stage: the identity's **manager**, the entitlement's **owner** (falling back to the source
owner), or the source's **owner**.

- An item starts at stage 1. **Approve** sends it to the next stage; **approve at the last stage**
  completes it. A **revoke at any stage wins immediately** and opens the remediation task through
  the normal path — later stages never see it.
- A stage whose reviewer cannot be resolved is **skipped audited** (`campaign.stage_skipped`,
  reason `no_reviewer`) and the item falls through to the next stage. If the *final* stage has no
  reviewer, the campaign reviewer decides — accountability never disappears. Nothing is ever
  auto-approved.
- Only the resolved stage reviewer (or the campaign reviewer, or an administrator) may decide;
  anyone else gets `403`.
- Campaigns without stages behave exactly as before — the stage engine only runs when stage rows
  exist. Stages can be edited while the campaign is a draft (`PUT /api/campaigns/{id}` with
  `stages`); `GET /api/campaigns/{id}/stages` lists them.

Every stage decision is audited; item metrics, exports and reports keep their meaning (the item's
own columns reflect the final outcome only).

### Compliance sign-offs

When a campaign completes, an **administrator or the campaign reviewer** can record a **sign-off**:
a required free-text statement plus the sha-256 of the campaign summary. Several sign-offs can be
recorded; each is audited (`campaign.signoff`) with the hash, so the signed summary is bound into
the audit chain. `GET /api/campaigns/{id}/signoffs` lists them.

### Evidence package

Attach **screenshots, video or voice** to a completed review as evidence, bound to the audit chain:

- **Upload** (`POST /api/campaigns/{id}/evidence`, multipart): allowed for an administrator, the
  campaign reviewer or an item assignee. The file is stored on disk under `SIA_MEDIA_DIR`
  (default `./data/media`); only metadata plus the **sha-256** live in the database, and the hash
  is carried inside the `evidence.uploaded` audit entry — the binding between the bytes and the
  certification record.
- **Guards**: a MIME whitelist — images (png/jpeg/webp), video (mp4/webm), voice (wav/mp3/m4a) —
  anything else is `415`; a per-file cap (`SIA_MEDIA_MAX_FILE_MB`, default 200) and a
  per-campaign total cap (`SIA_MEDIA_MAX_TOTAL_MB`, default 2048), answered `413` with an
  `evidence.quota_exceeded` audit entry before anything is written.
- **Download** is audited with the hash (`evidence.download`), so you can prove who took a copy of
  what. **Delete** is administrator-only and audited (`evidence.deleted`).
- **Summary PDF**: `GET /api/campaigns/{id}/summary.pdf` renders the stage-by-stage decisions, the
  sign-offs (statements + hashes), the evidence index and the live audit-chain verification
  (`verify_chain`) — the sign-off hash binds exactly these bytes.

`scripts/backup.sh` includes the media directory in the archive (and prints its total size);
`scripts/restore.sh` restores it.

### Who has this access

`GET /api/who-has` answers, for exactly one of `entitlement_id`, `access_profile_id` or
`business_role_id` (none or several is `422`), every identity that holds the access and **the path
it came through**: directly via an account, via an assigned access profile, or via a catalog role
grant. Administrators and auditors only. The UI adds a **Who has this access** panel on
entitlement and business role pages.

Entitlements also gain an **owner** field (editable on the entitlement page; a hand-set owner is
never overwritten by a sync). It feeds the *entitlement owner* campaign stage and the ownership
work in later phases.

## 10. Separation of duties policies

A **policy** names two *sides* of access that must never sit on one identity. Each side is a list
of **members**, and each member is one of:

- an **entitlement** — a single group / role / permission on a source;
- an **access profile** — the profile as a whole (it matches when the identity holds **every**
  entitlement of the profile);
- a **catalog role** — any entitlement linked to that shipped role (a disabled vendor or a
  retired role is dormant and does not count; a custom role is referenced by its id).

An identity **violates** a policy when it holds at least one member of side A *and* at least one
member of side B through its **active** accounts. Each violation carries **evidence** that names
the entitlements and the members through which each side is held — so you can explain the
conflict as "held *X* through *members* and *Y* through *members*".

- **Enforcement** — `block` refuses the grant at submit time (409 with the conflict list);
  `warn` lets it through and records the conflict on the request (`policy_flags`) so the
  requester and every approver see a banner, while the decision stays allowed.
- **Evaluation** is idempotent and runs on every successful sync (scoped to the identities with
  accounts on that source), on policy create/update, on a manual access-profile assignment, and
  from *Evaluate now*. A violation is `open` when both sides are held, `acknowledged` after an
  administrator records a note (optionally with an *until* date — past that date it reopens while
  the conflict is still present), and `resolved` once access is removed. Nothing is auto-remediated:
  acknowledgement and resolution are always a human decision.
- **Scope** — a policy can apply to all sources or to a chosen list. The what-if check
  (`POST /api/policies/check`, also the request modal's live preview) shows the conflicts a grant
  *would* cause before anything is written.

Shipped **example** policies are inactive and clearly marked; *Use example* activates one with
your confirmation. They encode a reading of the vendor role sets, not a vendor mandate — check the
sides against your own directories before you rely on them.

## 11. Email and notifications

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

### Notifications: who, what, when, why

Every governance email is driven by a **notification policy**: *who* receives it (the role — the
reviewer, the remediation assignee, the administrators), *what* it says (a template), *when* it
is first sent and how it repeats, and *why* (the event and the reference it points to). Strong
defaults are seeded on first boot; nothing has to be configured for a campaign to be followed up.

**Settings → Email** opens the configuration modal, which has two governance tabs for
administrators (plus Connection and Notifications):

- **Reminders &amp; escalation** — the policies: one row per event with **Enabled**, **Repeat
  every** (number + unit: minutes, hours, days, weeks, months), **Max repeats** (`max_repeats`;
  empty = until acted upon), **Escalate after** (number of repeats; empty = never — escalation
  mails the administrators), **Digest** (one mail per recipient per interval listing every open
  item, instead of one mail per item) and **Repeat only while pending &gt; N** (`repeat_while_pending_gt`;
  0 = today's behaviour: repeat while anything is pending). **Reset all to defaults** restores
  every row; each row also has its own **Reset**. The subject and intro text are edited on the
  templates tab.
- **Message templates** — the subject and intro text per event with a live preview and the full
  placeholder catalogue. Placeholders are filled from the event; a missing role *name* renders the
  literal "not set", a missing role *email* (or any other value) renders empty, and a subject
  containing a line break is refused. The live preview resolves the placeholders with sample data,
  including the structured `{entitlements_table}` (HTML in the HTML body, a text list in the text
  body).
- **Notification rules** — scoped overrides that replace the subject/intro and add recipients for
  a matching event (see below).
- **Branding** — an optional colour, logo and signature applied to every outbound mail (see
  below).

| Event (`event_key`) | Default schedule | Stop / escalate | Sent to |
|---|---|---|---|
| `certification_review_pending` | every 7 days | — / — | each reviewer with pending items |
| `certification_overdue` | every 1 day (once the due date passed) | — / after 1 | reviewer, then the administrators |
| `remediation_open` | every 3 days | — / after 3 | the task assignee (technician / owner / admins) |
| `reassignment` | one-shot (sent once) | 1 / — | the new assignee |
| `remediation_detected` | one-shot | 1 / — | the assignee, when a sync verified the removal |
| `remediation_still_present` | one-shot | 1 / — | the assignee, when a sync still finds the access |
| `self_approval_override_pending` | every 2 days | 10 / after 3 | the administrators |
| `access_request_approval_pending` | every 2 days | 10 / after 3 | the approvers of an access request |
| `access_request_fulfilment_pending` | every 2 days | 10 / after 3 | the grant task's assignee |
| `lifecycle_event` | one-shot (sent by an automation rule) | 1 / — | the manager, source owner, source technician and administrators |

**How the schedule works.** The first occurrence is sent when the event happens (a campaign starts,
a task opens, an item is reassigned). The scheduler then scans the open references every 30
seconds and in every scan, for each open reference and each recipient, sends the next occurrence
only when the repeat interval has elapsed since the previous one and `max_repeats` has not been
reached (`POST /api/notifications/scan` runs a scan on demand; it is idempotent within the
interval). Month arithmetic is calendar-based (Jan 31 + 1 month = Feb 28/29), never 30 days.
Acting on the item — deciding, completing the task, approving the override — closes the schedule
for that reference and recipient, so no further reminder leaves. `GET /api/notifications/states`
shows every reminder state with its occurrence count, next due time and close time (an
administrator can read it; `open=true` lists only the open ones), and the email delivery log holds
the mails that were sent.

Minutes are an allowed unit for demonstrations and tests; the defaults are in days because a
certification is not urgent on the minute. A campaign can carry its own `reminder_policy`
(`repeat_every`, `repeat_unit`, `max_repeats`, `escalate_after_repeats`, `enabled`) which
overrides the global row for that campaign only.

### Role, structured and count variables

Templates are not limited to the item's name and count. Every event's reference resolves the
people involved, the scope and the totals, so a subject or intro can read naturally:

| Placeholder | Meaning | Empty / absent |
|---|---|---|
| `{reviewer_name}` / `{reviewer_email}` | the campaign reviewer (or the item's effective assignee) | "not set" / empty |
| `{manager_name}` / `{manager_email}` | the identity-under-review's manager | "not set" / empty |
| `{source_owner_name}` / `{source_owner_email}` | the source's owner | "not set" / empty |
| `{technician_name}` / `{technician_email}` | the source's technician, else the default technician | "not set" / empty |
| `{requester_name}` / `{requester_email}` | who requested (access request or override) | "not set" / empty |
| `{approver_names}` / `{approver_emails}` | the pending approvers, comma-separated | "not set" / empty |
| `{decided_by}` | the login/name of whoever decided the item | "not set" |
| `{assignee_name}` / `{assignee_email}` | the current assignee of the item/task | "not set" / empty |
| `{sources}` | comma-separated names of the sources in scope | empty |
| `{entitlements_table}` | the in-scope entitlements (see below) | empty |
| `{total_count}` / `{decided_count}` / `{completion_percent}` | the campaign's totals (1 / 0 or 100 for a single task or request) | 0 |
| `{open_campaign_count}` | digests only — the number of open campaigns listed | 0 |

`{entitlements_table}` renders as an HTML table with the columns **Entitlement | Source | Identity
| Privileged** in the HTML body and as one "Entitlement — Source — Identity — Privileged" line per
row in the plain-text body; it is capped at 20 rows with "and N more" appended. The existing
`{campaign_name}`, `{identity_name}`, `{item_name}`, `{source_name}`, `{pending_count}`,
`{due_date}`, `{link}` and `{occurrence}` placeholders are unchanged.

### Scoped notification rules

A **notification rule** overrides what an event says and adds recipients, but only for a matching
scope. A rule is "event + scope + optional subject/intro + extra recipients":

- **Scope** — **All** (every match), **A specific source**, **A specific access profile**, or
  **Privileged items only** (references whose entitlements include a privileged one).
- **Extra recipients** — a role (`manager`, `source_owner`, `technician`, `administrators`, or
  **Other** with a specific identity) or an explicit identity. Each is *added* to the event's
  normal recipients, deduped; a rule naming `administrators` (or an unresolvable role) falls back
  to the administrators exactly as escalation does.
- **Template override** — the rule's subject and intro (when set) win over both the policy's own
  text and the template row.

When more than one rule matches a reference, the **most specific scope wins**:
`privileged_only` &gt; `access_profile` &gt; `source` &gt; `all`; at equal specificity the lowest
id wins. Create, edit and delete rules on the **Notification rules** tab; every write is audited
(`notification.rule_create|update|delete`).

### Digest

Setting a policy's **Digest** toggle on collapses a repeating event into **one mail per recipient
per interval** that lists every open item, instead of one mail per item. The digest is sent on
the policy's own `repeat_every`/`repeat_unit` cadence and lists each open campaign (name +
`pending_count` + due date + link), task (identity + item + source) or request (identity +
profile + approvers) with its action link. `{open_campaign_count}` is the number of open campaigns
listed. A recipient with no open items gets no digest; acting on the underlying items closes the
digest for that recipient. `repeat_while_pending_gt` still applies to a digest (for example
"repeat only while pending &gt; 0" stops once nothing is open).

### Email branding

The **Branding** tab carries an optional organisation identity applied to every outbound mail:
a **brand colour** (`#rrggbb`), a **logo URL** (with alt text) and a **signature**. The colour
recolours the header and button accents, the logo appears as an image in the HTML header, and the
signature is appended to the footer. Blank fields keep the default look. The logo is fetched by
the recipient's mail client (never the server — the URL is only checked for a valid `http(s)`
scheme with no line breaks), and the signature is plain text, HTML-escaped at render. Save is
audited (`email.branding_update`).

**In-app notifications.** Every recipient who has a login also gets a row in the **bell** (unread
count in the top bar; **Mark all read**). Email goes to the linked login's address when there is
one, otherwise to the identity's email.

### Managers, owners and technicians

The "who" of routing uses three mappings, each maintained in one place:

| Role | Where it is set | Used for |
|---|---|---|
| **Manager** | Identities → identity → **Manager** (modal), or supplied by the top authoritative source | auto-reassignment of self-review items, `manager` reassignment target, `manager` in approval routes |
| **Source owner** | Sources → source → **Settings** → Owner | the person responsible for the source; fallback for remediation and approvals |
| **Technician** | Sources → source → **Settings** → Technician (and a default technician in **Settings → Routing**) | remediation tasks (remove access), `technician` reassignment target |

A manager set by hand is **locked** until unlocked (§9, *Authoritative precedence*). The source
owner and technician are identities picked by search; they are *not* logins — the mail still goes
to the linked login's address when there is one.

**Routing settings** (the **Routing** card on the Settings page) hold the ordered default routes
per kind of action — **Revoked access → remediation** `technician → source owner →
administrator`, **Approvals** `manager → source owner`, **Fulfilment** `technician →
administrator` (the last two are the access-request defaults; see *Access requests* above) — plus
the **Default technician** used when a source has none, **Max open per identity** (default 5: a
person who already holds that many open remediation tasks is skipped when a new task is routed —
the task goes to the next role, usually the administrators, and the skip is recorded in
`route_used`; a *manual* reassign onto them is refused with a clear sentence), the independence
toggles (**Allow self-review** is the default copied into new campaigns) and the access-request
rules **Allow on behalf** and **Require justification**.
A *remediation* route is walked in order: a role is skipped when it resolves to nobody, to the
person under review, or to somebody at the open-task limit, and the first role that resolves
gives the assignee. An *approval* route is not walked — one row per role is opened in parallel,
and a role that resolves to the recipient or the requester is **locked**, never skipped.
review, or to somebody at the open-task limit, and the first role that resolves gives the
assignee. When nothing resolves, the administrators are used and `route_used.is_admin_fallback`
is `true`. A campaign may carry its own `revoke_route` (set in the create modal, **Revokes go
to**, which starts from the default) and its own **Allow self-review** switch.

### Compliance mapping

What "SOX-ready" means in Simplified-IAM, and where to look for the evidence. It follows the
controls matrix in `docs/briefs/phase-h.md`; the framework columns are pointers to the control
families the behaviour supports — not a certification claim; map them to your own control
register with your auditor.

| Control | Behaviour | Evidence | SOX ITGC | ISO 27001 | SOC 2 | NIST 800-53 | PCI DSS |
|---|---|---|---|---|---|---|---|
| Reviewer independence | reviewer ≠ person under review, enforced at decision time for everyone incl. admins; self-review items auto-reassigned to the manager at generation; an override needs a separate administrator's approval with a reason | audit `override.request` / `override.decide`, decision carries `override_id`, item history | Segregation of duties | A.9.2.3, A.9.4.2 | CC6.1 | AC-5, AC-6 | 7.2.2 |
| Requester ≠ approver, recipient ≠ approver | the recipient and the requester are excluded from every approval role; a role that still resolves to them is locked until a *different* administrator approves a self-approval override (reject → skipped, admin fallback) | audit `override.request` / `override.decide`, approval row `locked` + `skip_reason`, decision carries `override_id` | Segregation of duties | A.9.2.3, A.9.4.2 | CC6.1 | AC-5, AC-6 | 7.2.2 |
| Justification and request rules | justification required for privileged profiles (and optionally for all); duplicate / already-holds / cap enforced; the justification is shown to approvers and on the grant task | audit `request.create` (with the route), request detail | Access request, SoD | A.9.2.1, A.9.2.3 | CC6.1 | AC-2, AC-3 | 7.2.2 |
| Grants are executed and verified | every approved request opens a grant task (technician → administrator, never the recipient); closure by the assignee or detected by the next sync when every entitlement is held | audit `remediation.open` / `request.*`, task history, CSV export | Change management, operations | A.9.2.5, A.9.4.3 | CC6.2, CC7.1 | AC-2(3) | 7.2.3 |
| Reassignment integrity | reason required; never to the person under review; who / when / why kept on the item | audit `review.reassign`, `remediation.reassign` | SoD, management review | A.9.4.2 | CC6.1 | AC-5 | 7.2.2 |
| Revokes are executed and verified | every revoke opens a remediation task (technician → owner → admins); closure by the technician (≠ the identity) or verified by the next sync; "still present" is surfaced | task history, audit `remediation.*`, CSV export | Change management, operations | A.9.2.5, A.9.4.3 | CC6.2, CC7.1 | AC-2(3) | 7.2.3 |
| Notifications prove follow-up | reminder states with occurrence count and the outbox log | `/api/notifications/states`, email delivery log | Monitoring of controls | A.9.4.2 | CC7.1 | AC-2(3) | 7.2.3 |
| Data provenance | precedence order, `attribute_source` per identity, manual manager lock | audit `identity.precedence_update`, identity detail | Accuracy, completeness | A.9.2.1 | CC6.1 | AC-2 | 7.2.1 |
| Audit integrity / periodic review | hash chain on every write, verified on demand; periodic certification campaigns | `/api/audit/verify`, campaign reports | Audit trail, ITGC logging | A.9.4.4 | CC7.2, CC7.3 | AC-2(4), AU-9 | 7.2.4 |

## 12. Backup, restore and upgrades

### What is in a backup

A backup contains the **database** (which includes every source, account, identity, campaign,
request, audit entry and uploaded source file — uploads are stored in the database, not on disk)
plus any extra files in the data directory. It does **not** contain the secret key: neither the
`SIA_SECRET_KEY` environment variable nor the install-generated `secret.key` file is written into a
backup. Keep the key somewhere safe separately — without it the encrypted columns in a restored
backup cannot be read (see §12.3 for recovery).

### Backing up

Run `./scripts/backup.sh` (from the repository). It creates `backups/<timestamp>/` containing the
database snapshot, a `manifest.json` (app version, database kind, row counts) and a
`sha256sums.txt` so a copy can be verified later.

- **SQLite** — the script runs `python -m app.backup create` inside the app container, which takes
  a transactionally consistent copy with `VACUUM INTO` while the app keeps serving.
- **Postgres** — the script runs `pg_dump --clean --if-exists` inside the `db` container and then
  the same `manifest.json` / `sha256sums.txt`.

The readiness card reads the `manifest.json` copy in the data directory and warns when the last
backup is more than 7 days old.

### Restoring

Run `./scripts/restore.sh backups/<timestamp>`.

- **SQLite** — the snapshot file replaces `data/simplified-iam.db`; the app is restarted.
- **Postgres** — the dump is replayed into `simplified_iam` with `psql`.

After the restart the script verifies the audit chain (`GET /api/audit/verify` equivalent) and
prints the result. A restore is the **rollback path**: migrations are forward-only, so rolling
back an upgrade means restoring the previous database snapshot, not downgrading. The secret key in
use must be the one that created the backup.

### Recovery when the secret key is lost

The encrypted columns (`data_sources.connector_secret`, `email_settings.secret`,
`email_settings.oauth2_client_secret`) are AES-256-GCM under `SIA_SECRET_KEY`. If the key is lost,
the stored values cannot be recovered; re-enter the connector secrets / SMTP password after
setting a new key. The rest of the database (identities, accounts, audit chain) is unaffected.
To change the key without losing data, set `SIA_OLD_SECRET_KEY` to the previous key and run
`python -m app.rotate_secret_key` inside the app container.

### Upgrading

Migrations are **forward-only** and run automatically at startup (one of the app replicas takes a
Postgres advisory lock so two replicas never migrate at once; `SIA_RUN_MIGRATIONS=false` leaves
migration to the worker). To upgrade:

```bash
./scripts/backup.sh                              # 1. back up first
docker compose pull && docker compose up -d       # 2. pull the new image and recreate
```

Then check `/api/health` and the audit chain. If anything is wrong, stop the stack, run
`./scripts/restore.sh backups/<latest>`, and start the previous image. The CHANGELOG's
"Upgrade notes" lists anything an operator must do by hand.

## 13. Risk signals

The risk engine computes five signals per identity from data already in the database — nothing is
written back to any source. Each identity gets a cached **score** (`min(100, Σ signal weights)`)
and a **level** (`none` / `low` / `medium` / `high` from the configured thresholds). The signals:

| Signal | Fires when | Severity | Score |
|---|---|---|---|
| `dormant_account` | an active account's last activity is older than `dormant_after_days` | high when a dormant account holds a privileged entitlement, else medium | weight (+10 when privileged-dormant) |
| `privileged_exposure` | distinct privileged entitlements ≥ `privileged_count_threshold` | high at ≥ 2× the threshold, else medium | weight + 5 per entitlement over the threshold (cap 40) |
| `service_account_privileged` | a service account holds privileged entitlements | high | weight |
| `service_account_dormant` | a service account has a dormant account | medium | weight |
| `leaver_with_access` | lifecycle ∈ `inactive` / `terminated` or `is_active = false` while still holding access | high | weight |

**Service accounts** are classified by the manual `account_type` flag (which wins) or by the
configured name patterns (`^svc`, `^service[-_]`, `svc$` by default, matched case-insensitively
against the username and the account names). The identity detail page has a *Service account*
toggle (admin).

**Activity data** is read from `Account.attributes` — a source's *Last activity attribute* names
the attribute and *format* says how to parse it (`auto` tries ISO 8601, `YYYY-MM-DD`, Windows
FILETIME and Unix seconds; an unreadable value is *unknown*, never "now"). Per-type defaults: Entra
`lastSignInDateTime` (flattened from `signInActivity`), Google `lastLoginTime`; LDAP / SCIM / file
and Web API start unset — an account with no activity data is *unknown* and never counted as
dormant.

**Limits.** The data is only as good as the last sync: the engine reads what the connectors
persisted. Activity timestamps come from the source system's own clock; timezones are normalised
to UTC. The score is a prioritisation aid, not a verdict — it is meant to bring the risky
identities to the top of the list, never to make an access decision by itself.

Evaluation runs on every successful sync, after an identity edit that changes lifecycle / active /
account type, and on **Evaluate now**; the **Settings → Risk** modal adjusts the thresholds,
weights, patterns and per-signal toggles (saving re-evaluates everyone).

## 14. Campaign templates and recurrence

A **campaign template** runs the same certification on a schedule instead of creating it by hand
each time. Open **Campaign templates** (admins and auditors; admins can edit).

- **Scope** is the same as the campaign creator: all sources, a chosen subset, and optional
  entitlement types.
- **Reviewer mode** is *Fixed reviewer* (one identity reviews every item) or *Manager* — "each
  manager reviews their own team".
- **Due in days** sets the campaign's due date; **Reminder days before** is a comma list of days
  before the due date to nudge the reviewer (an empty list uses the global notification default).
- **On due date** chooses what happens when the campaign passes its due date: *Keep pending*
  (`none`), *Auto-approve pending decisions* (`auto_approve`), or *Escalate to administrators*
  (`escalate`).
- **Recurrence** is *One-off*, *Weekly*, *Monthly*, *Quarterly* or *Yearly*; the monthly family
  takes a *Day of month* (1–28). A one-shot can also set a single *Next run* date in the editor.
- **Start campaigns immediately** starts each generated campaign; when off, the campaign is left
  as a draft.

### Manager reviews

With **Manager** reviewer mode, a run groups the in-scope identities by `manager_identity_id` and
starts **one campaign per manager** — "Q1 access review — Alice Anderson's team" — with
`scope.identity_ids` set to that manager's team and the manager as reviewer. Identities without a
manager go to the **fallback reviewer**'s campaign; when no fallback is set they are skipped and
listed in the run summary. A manager's campaign that ends up with zero review items is not started
(`start_campaign` refuses an empty campaign) and is noted in the run summary.

### Idempotent runs

Each run records `scheduled_for = next_run_at` before it starts, and that pair is unique, so a
second scheduler tick in the same window is a no-op. **Run now** is also idempotent per minute.
`next_run_at` is recomputed after each run (or set from the editor on create); disabling a
template (`Active` off) stops future runs but never touches campaigns that are already running.
Deleting a template nulls the `template_id` on its campaigns but leaves them alone.

### Due-date actions

The notification scan extends Phase G's `scan_campaigns`. A campaign past `due_at` with
`on_due = auto_approve` decides its pending items once — `decision = approved`, `decided_by =
"system:auto-approve"`, comment "Auto-approved at the due date (<template>)" — writes one
`campaign.auto_approve` audit entry with the count, and completes the campaign (the completion
mail follows). A second scan changes nothing. `escalate` sends the overdue escalation to admins
even when the global escalation toggle is off; `none` leaves today's behaviour. The per-campaign
reminder override wins over the global `reminder_days_before`. Manual **Complete** stays available
for every mode.

## 15. Reports

Open **Reports** (admins and auditors). Six built-in reports cover the most common governance
questions; each is a function over the live database, so a report always reflects the current
state.

| Report | Contents |
|---|---|
| `access_review_status` | open campaigns: name, reviewer, due, items, decided, pending % |
| `violations_open` | unresolved separation-of-duties violations |
| `risk_high` | identities at high/medium risk with their signals |
| `requests_30d` | access requests from the last 30 days, by status and profile |
| `privileged_entitlements` | privileged entitlements: source, holders, catalog name, basis |
| `sync_health_30d` | sync runs from the last 30 days: source, runs, failures, last duration, uncorrelated |

### Export on demand

**Export** runs the report now and writes a UTF-8 CSV (RFC 4180 — the same writer as the campaign
export) under the data directory, then shows it in **Run history** with a **CSV** download link.
`GET /api/reports/runs/{id}/download` serves the file with a `text/csv` content type and an
attachment disposition; it requires an authenticated admin/auditor session.

### Schedules

**New schedule** picks a report, a cadence (*Daily* / *Weekly* / *Monthly* with weekday / day of
month), a time of day, and recipients — app users with an email address plus extra addresses
(comma-separated). A run is created once per scheduled window (unique on `schedule_id` +
`scheduled_for`). The delivered mail carries the row count, the first ten rows as a table and a
link to the run — **no attachments** (the sender stays text/html only). **Run now** queues a run
for a schedule immediately.

### Retention

Runs and files older than `report_retention_days` (default **90**, set by `SIA_REPORT_RETENTION_DAYS`)
are deleted by the scheduler's `report_retention` job. Times are stored in UTC and shown in the
browser's local time.

Every write is audited: `report.export`, `report.schedule_create`, `.schedule_update`,
`.schedule_delete`, `.schedule_run`.

## 16. Lifecycle events & automation

Simplified-IAM turns the before/after of every source sync into a small set of **lifecycle
events**, then lets you attach **bounded automation rules** to those events. There is no scripting
and no expression language — a rule is built from fixed dropdowns, so what it can do is always
inspectable at a glance.

### Lifecycle events

When a sync applies a snapshot, the engine records the differences it saw:

| Event | When it is derived |
|---|---|
| `joiner` | an identity appears (no identity before, active-leaning after) |
| `mover` | an existing identity's department, location, cost centre or title changed |
| `leaver` | an identity transitioned into a leaving state (see §13 and F2.8) |
| `access_granted` | an identity gained an entitlement |
| `access_removed` | an identity lost an entitlement |

Derivation is a **defensive sync-end hook**: if it ever fails it is logged and the sync itself
still succeeds. It is **idempotent** — each event carries a unique `dedupe_key`, so re-running the
same sync (or re-uploading an unchanged file) derives nothing new.

Two places surface them, both read-only:

- **Lifecycle events** (the Identity sidebar group) — the global log with filters for event type
  and source. Administrators and auditors see every event; reviewers see only their own
  identity's events.
- **Identity detail → Timeline** — a merged, chronological view of that identity's lifecycle
  events *and* its audit entries.

### Automation rules

An automation rule is **one event → one condition → one action**, chosen from fixed enums:

- **Condition** — `always`, `source`, `department`, `account_type`, `privileged`, or
  `lifecycle_state`. The value is a bounded field (a source, a list of departments, an account
  type, true/false, or a list of lifecycle states) — no free-form expression.
- **Action** —
  - **Notify** — send the `lifecycle_event` notification (see §11) through the normal email
    pipeline to a chosen set of roles — `manager`, `source owner`, `technician` (the remediator),
    `reviewer` (the certification reviewer), `administrators`, or the event's identity. An
    unresolvable role falls back to the administrators. This is a one-shot mail, not a tracked
    reminder.
  - **Open a task** — open a Phase H remediation task: **remove** the event's entitlement,
    **grant** the event's entitlement, or **review** the identity. The task is routed through the
    existing routing (reviewer for `review`; technician → source owner → administrators for
    `remove`/`grant`), so its assignee is notified by the task's own machinery.
  - **Create an access request** — raise an access request (Phase H) for an access profile.
  - **Mark** — set the identity's `lifecycle_state` or `is_active` flag to a chosen value, then
    **announce** the change through the `lifecycle_event` notification to the manager and the
    identity (a lifecycle-state change is never silent).

### Seeded templates & cloning

A fresh installation ships three **enabled templates** — `joiner` → *Open a task (review)*,
`mover` → *Open a task (review)*, `leaver` → *Open a task (remove)*, all with the `always`
condition — so the reviewer (join/move) and the remediator (leave) get a task out of the box. Each
rule row and the editor header carry a **Clone** action: cloning duplicates a rule into a new
`disabled` draft with a `(copy)`-suffixed name, leaving the template untouched for the next clone.
Tune the copy (condition, action, recipients), dry-run it, then enable it.

When more than one enabled rule matches an event, **most-specific wins**: an explicit condition
beats `always`, and equal specificity resolves to the lowest rule id — so exactly one rule wins
per event and actions never compose unexpectedly.

### Fire-once evaluation

The scheduler runs a leased `automation_rules` job that evaluates each **unprocessed** event once.
A rule firing is recorded in an `automation_runs` row that is UNIQUE on the event, so the same
event is never fired twice — even across restarts or competing processes. An event with no
matching rule is left unprocessed (it will fire later if a rule is added); a single failing action
is audited as `automation.rule_failed` and never blocks the rest of the sweep.

**Automation → Evaluate now** runs the same sweep on demand. Every fire is audited
(`automation.rule_fired` / `automation.rule_failed`).

### Dry-run editor

The rule editor's **Dry run** panel previews exactly what a rule would do against the current
unprocessed events — it shares the same matcher and the same action-description builder as the
live engine, and it writes nothing. Use it before saving to confirm a rule will reach the
identities you expect.

RBAC mirrors the rest of the app: administrators manage rules and evaluate; auditors read them;
reviewers see only their own lifecycle events.

## 17. Time-bound access, delegation & bulk requests

Access requests (see §9 *Access requests* and the *Access requests* / *My requests* pages) grow
three capabilities: a request can be **time-bound** (an optional start and/or expiry window), an
approver can **delegate** their authority to someone else for a window, and many requests can be
submitted in **one bulk call** — optionally scheduled to become active at a future date.

### The access window

A request carries two optional fields — **Start** and **Expiry** (both UTC):

- **Start** — the earliest time the access should become active. A request with a future Start
  still routes and collects approvals immediately; when every approval is in it enters a
  **Scheduled** status and *no grant task is opened yet*. At the Start time, the leased
  `time_bound_access` scheduler job (or *POST `/api/time-bound/run`*, administrator) opens the
  grant task and sends the `request_activated` mail. Scheduling a request "to become active at a
  future date" is the same field.
- **Expiry** — the time the access is revoked automatically. After the request is fulfilled, at
  Expiry the scheduler opens one **remove** remediation task per profile entitlement the recipient
  still holds, moves the request to a terminal **Expired** status and sends the `request_expired`
  mail. The remove tasks carry the normal verification state (pending → removed by the next sync).

Window rules: Expiry must be after Start, and Expiry must be in the future at submit. A request
whose entire window is already in the past is refused with a 422. **Scheduled** requests still
count as *open* (a duplicate request for the same profile is refused while one is scheduled);
**Expired** is terminal, so re-requesting after expiry is allowed.

The deadline state is visible everywhere the request is shown: **Scheduled** / **Expired** badges
and a deadline line ("Starts …", "Expires … · in N days", "Expired …") on the cards, the drawer,
and the **Scheduled** / **Expiring 30 d** counters on the *Access requests* page. Auto-grant and
auto-revoke only **open tasks** — they never write to a source.

### Approver delegation

An approver going on leave can hand their approval authority to another identity for a window.
Under *Delegations* (the Access sidebar group, or *Settings*), create a delegation naming the
**delegate**, the **Start**/**End** window and a **reason**. From then on, any approval role that
resolves to the delegator is assigned to the **delegate instead** — the approval row records
"<Delegate> acting for <Delegator>" (`delegated_from_identity_id`), and the same chip appears in
the routing preview and the request drawer. This is **substitution, not parallel** review: the
delegate receives the row in place of the delegator, and the self-approval exclusions still apply
to the delegate (a delegate cannot approve their own access).

- **One active delegation per delegator.** Creating a new active delegation **ends the current
  one** (the UI states this: "A new delegation ends the current one"), audited as
  `delegation.superseded`.
- **Cancel** — the delegator or an administrator cancels an active delegation (`delegation.cancel`).
  Past / ended delegations are immutable (they are the audit trail).
- **Validity** — the delegate must be a different, active identity; End must be after Start and in
  the future; a reason is required. Delegation is checked lazily at routing time, so no scheduler
  job is needed to expire one — a delegation simply stops resolving once its window passes.
- **Scope** — delegation applies to **approval routing only** (submit, preview, reassign), never to
  fulfilment or remediation routing.
- **RBAC** — an identity manages only their own delegations; an administrator manages any; an
  auditor is read-only. Every write is audited.

### Bulk requests

*My requests* and *Access profiles* offer a **Bulk request** entry point: multi-select several
requestable profiles and submit them in one call, with an optional Start/Expiry applied to every
item. `POST /api/requests/bulk` runs each item inside its own savepoint (reusing the normal
single-request validation — duplicate, already-holder, cap, justification, SoD and routing), so
one bad item never rolls back the others. The result reports exactly what happened — "2 requested,
1 failed: duplicate" — with a per-item reason. A bulk item is validated exactly like a single
request.

## 18. Search, saved views, bulk actions & localization

### Global search

The top-bar search box queries a single grouped endpoint, `GET /api/search?q=&limit=`, and returns
matches across eight groups — identities, accounts, entitlements, sources, access profiles,
campaigns, catalog roles and access requests. Every result carries a `type`, `label` and `href`
the UI renders directly, and the scope matches the corresponding list endpoint, so search never
leaks more than a list page would:

- **admin** sees everything;
- **auditor** sees read-only scope;
- **manager** sees their own team;
- **end user** sees their own access.

`Cmd/Ctrl+K` or `/` focuses the box; `↑`/`↓`/`Enter`/`Esc` navigate the grouped dropdown.

### Saved views

The core list pages (Identities, Accounts, Entitlements, Access Requests, Sync Runs, Audit) carry a
**Saved views** dropdown that snapshots the current filter, column and sort state under a name.
Views are per-user: each user edits their own, and administrators can read everyone's for support.
One view per page can be marked **default** and is applied automatically on open. The endpoints are
`GET /api/saved-views?page=`, `POST /api/saved-views`, `PUT /api/saved-views/{id}`
(rename/set-default) and `DELETE /api/saved-views/{id}`.

### Bulk actions

Tables with checkbox selection show a bulk bar with the selected count and the available actions.
v1 actions are: identity **enable/disable** (`PATCH /api/identities/bulk-state`), access-request
**cancel** (`POST /api/requests/bulk-cancel`) and entitlement **CSV export**. Each bulk write is a
single audit entry with a per-item `{done, failed}` result, and never writes back to a source.

### Localization

Users pick a **language** and a **time zone** from the user menu. The language drives the interface
text (and date/number formatting via `Intl`); the time zone drives every rendered timestamp. An
instance-wide `ui_settings` singleton supplies the defaults (`en` / `UTC`) for users who have not
chosen their own. The database keeps storing UTC throughout — the offset is applied only at render
time. Seeded data, catalog descriptions, audit detail payloads and backend error strings stay in
English (they are data, not UI).

## 19. Integrations (webhooks, API keys, syslog, ITSM sync, ingestion, config transfer, launch links)

Phase Q wires Simplified-IAM outward: events leave through webhooks, audit flows to syslog,
tasks sync to ServiceNow/Jira, vendor audit logs come in, configuration moves between
instances, and machine principals authenticate with API keys. Every write is audited; every
outbound URL passes the SSRF guard.

### Webhooks & the event stream

Every audit entry can notify the outside world. A webhook subscribes with patterns — `*`
(everything), `domain.*` (e.g. `remediation.*`) or exact actions — and each matching entry
queues a delivery with `X-SIA-Event-Id`, `X-SIA-Event-Type` and an `X-SIA-Signature: sha256=…`
HMAC header computed from the webhook secret. Delivery is retried on a 1/5/15/60/240-minute
backoff and exhausts after 12 attempts; the per-webhook deliveries list shows every attempt and
its response. `GET /api/events` browses the raw stream, `GET /api/events/catalog` lists every
emittable action by domain, and **Test** sends a signed sample payload. Admin only.

### API keys

Machine integrations (CI, ticketing pollers) authenticate with `sia_…` keys instead of a human
login. Create one under `POST /api/auth/api-keys` with a name and any existing role — the
secret is shown exactly once, the row then shows only its prefix. The key rides
`Authorization: Bearer sia_…` or `X-API-Key` and carries the role's full RBAC; every request is
audited under the machine principal. Keys support expiry and revocation, and `last_used_at`
shows whether an integration is still alive.

### Audit export to syslog

`/api/audit/syslog/settings` points the export at a UDP or TCP collector (host, port, facility
local0–local7, app name). A cursor walks the immutable audit ids and ships RFC 5424 lines whose
`sia@48596` structured data carries the entry's hash and the previous hash — a SIEM can verify
chain continuity without database access. A failed batch keeps the cursor and retries on the
next scheduler tick; **Test** sends one line immediately.

### ServiceNow / Jira task sync

Configure one enabled ITSM connection (`/api/integrations/itsm`: kind, base URL, username,
credential, table or project, `sync_on_create`). Opening a remediation task creates the
incident/issue; marking it done or cancelled closes it; the task row then carries
`external_system`, `external_ref`, `external_url` and `external_status`. The remote status is
refreshed for **visibility only** — closing a SIA task stays a technician decision. Push a
specific task now with `POST /api/remediation/tasks/{id}/external-sync`.

### Ingestion connectors

Point a connector at Entra sign-in logs (client credentials), AWS CloudTrail `LookupEvents`
(access key + secret) or the Okta system log (SSWS token) and the scheduler pulls on its
interval into `ingested_events` — vendor ids dedupe per connector, actor emails correlate to
identities where possible, and the first pull looks back only 15 minutes rather than importing
history. `GET /api/integrations/ingestion/events` browses what arrived; **Pull now** forces a
run.

### Configuration export / import

`GET /api/config/export` downloads a versioned JSON envelope of instance configuration —
sources (connection, correlation, schema; **no secrets, ever**), notification rules, routing
defaults, automation rules, webhooks, syslog, ITSM, ingestion and launch links.
`POST /api/config/import` applies one: `dry_run` (the default) reports what would change,
`overwrite` defaults to false so import only creates missing rows keyed by natural keys.
Credentials are never transferred — re-enter them after import.

### Launch links

Operational URLs (runbooks, consoles, tickets) recorded with their usage: every
`POST /api/launch-links/{id}/launch` records who launched what, when and from which IP, and
returns the URL for a new tab. Auditor-visible, admin-managed.
