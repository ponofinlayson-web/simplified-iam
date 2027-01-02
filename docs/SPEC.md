# Simplified-IAM — Product Specification (v1)

**Simplified-IAM** is a self-hosted, open-source identity governance & administration (IGA) web
application: a clean-room alternative to SailPoint IdentityNow for teams that need the core loop —
connect sources → aggregate & correlate identities → govern access — without the enterprise price.

- Public repo, MIT license. Product name: **Simplified-IAM** (simplified-iam.com).
- This document is the contract. Build to it; do not re-litigate scope mid-phase.

## 1. Personas

| Persona | Needs |
|---|---|
| **IAM admin** | Connect sources (files, LDAP/AD, Entra, REST APIs), configure sync + correlation, see run history and errors, manage identity profiles |
| **Auditor / reviewer** | Review who has what, certify access in campaigns, export/verify the audit trail |
| **Manager** | See their team's access, act on reviews assigned to them |
| **End user** | Sign in (password, directory password, or Microsoft SSO), view own access |

## 2. Product principles

1. **The loop is the product**: sources → accounts → correlation → identities → entitlements →
   governance. Every screen ladders up to it.
2. **Read-only connectors in v1.** Aggregation reads; nothing writes back to a source. Safety by
   default.
3. **Deterministic sync.** A sync run is all-or-nothing, recorded, and re-runnable. A failed run
   never half-applies.
4. **Beautiful & calm UI.** Dense where it helps (tables, stats), generous where it delights
   (dashboard, empty states, wizard). One design system, light + dark.
5. **Self-hostable in one command.** `docker compose up` or `uv run` + `npm run dev`. SQLite by
   default, Postgres when you want it.

## 3. Domain model

```
IdentityProfile 1──* Identity 1──* Account *──1 DataSource (Source)
                        │              │
                        │              └──* EntitlementRef *──1 Entitlement *──1 Source
                        ├──* AccessProfile (per source bundle of entitlements)
                        └──* CertificationItem *──1 Campaign
SyncRun *──1 Source          AuditEntry (append-only, hash-chained)
User (admin login) 1──1 Identity (optional)
CorrelationRule *──1 Source (ordered criteria)
```

### 3.1 Source (data_source)

| Column | Type | Notes |
|---|---|---|
| id | PK | |
| name | text unique | e.g. "Corporate AD" |
| description | text? | |
| source_type | enum | `delimited_file` \| `ldap` \| `entra` \| `web_api` |
| owner_identity_id | FK? | accountable owner |
| is_authoritative | bool | authoritative sources can have identity profiles |
| is_active | bool | inactive sources are skipped by scheduler |
| connector_config | JSON | non-secret, per type (see §5) |
| connector_secret | text? | bind password / client secret / API key — **never returned by the API** |
| account_schema | JSON | attribute definitions: name, type, is_entitlement, is_multi_valued |
| correlation_config | JSON | ordered [{account_attr, identity_attr, ignore_case}] |
| sync_interval_minutes | int? | null = manual only |
| next_sync_at / last_sync_at | datetime? | |
| delete_guard_percent | int | default 10 — abort run if missing accounts exceed this % |
| created_at / updated_at | datetime | |

### 3.2 Account (account)

`source_id` FK, `native_id` (account ID on the source), `account_name`, `display_name`,
`email`, `attributes` JSON (full flattened record), `is_active`, `is_orphan` (uncorrelated),
`identity_id` FK nullable, `first_seen_at`, `last_seen_at`. Unique `(source_id, native_id)`.

### 3.3 Entitlement (entitlement)

`source_id` FK, `name`, `display_name`, `description`, `entitlement_type` (group/role/permission/
app_role/license), `is_privileged` bool, `attributes` JSON. Unique `(source_id, name)`.
Account↔Entitlement is **many-to-many** (`account_entitlements` junction) — an account can hold
many entitlements.

### 3.4 Identity (identity)

`username` unique, `email`, `display_name`, `first_name`, `last_name`, `manager_identity_id` FK?,
`department`, `title`, `location`, `lifecycle_state` (`active`/`inactive`/`leave`/`prehire`/
`terminated`), `identity_profile_id` FK?, `attributes` JSON, `is_active`, timestamps.

### 3.5 IdentityProfile (identity_profile)

`name`, `source_id` FK (the authoritative source), `priority` int, `auth_mode`
(`local`/`ldap`/`entra_oidc`), `auth_source_id` FK? (for PTA), `attribute_mappings` JSON
(identity_attr ← source_attr), `is_active`.

### 3.6 SyncRun (sync_run)

`source_id` FK, `status` (`pending`/`running`/`success`/`failed`/`cancelled`), `trigger`
(`manual`/`schedule`), `started_at`, `finished_at`, `stats` JSON (`accounts_seen`,
`accounts_created`, `accounts_updated`, `accounts_missing`, `entitlements_created`,
`identities_created`, `identities_updated`, `accounts_linked`, `entries_skipped`), `error` text?,
`logs` JSON (last 200 step lines). Partial unique index: one in-flight run per source.

### 3.7 AccessProfile, Campaign, AuditEntry

- **AccessProfile**: `name`, `description`, `source_id` FK, `entitlement_ids` (junction), `owner`,
  `is_active`.
- **Campaign**: `name`, `description`, `status` (draft/active/completed/cancelled), `scope` JSON
  (source ids / all), `reviewer_identity_id` FK, `due_at`, timestamps. **CampaignItem**: `campaign_id`,
  `identity_id`, `entitlement_id`, `decision` (pending/approved/revoked), `comment`, `decided_at`.
- **AuditEntry**: append-only; `actor`, `action`, `entity_type`, `entity_id`, `details` JSON,
  `created_at`, `prev_hash`, `hash` (SHA-256 chain). `GET /api/audit/verify` walks the chain.

### 3.8 SaaS role catalog (Phase F, F2)

- **CatalogVendor / CatalogRole**: shipped, versioned data — vendor, product, docs URL, licence
  note, reviewed date, `enabled` (tenant's choice; seeded from the file's `enabled_by_default` on
  first sight and never changed by a reload); role `key` (stable across refreshes), `name`, vendor
  `description`, `category`, `tier` (owner/admin/member/other), `privileged` + `privileged_basis`
  (`vendor_marked | sensitive_action | curated | custom`) + `privileged_detail`, `source_url`,
  `actions` (Entra), `is_default`, `origin` (`native | custom`).
- **Twenty-four vendors, five enabled by default** (`microsoft-entra-id`, `google-workspace`,
  `okta`, `github`, `slack`; disabled until enabled: `atlassian`, `gitlab`, `datadog`, `zendesk`,
  `aws`, `oracle-oic`, `oracle-epm`, `oracle-oci`, `oracle-fusion`, `salesforce`, `servicenow`,
  `snowflake`, `mongodb-atlas`, `confluent-cloud`, `databricks`, `cloudflare`, `hubspot`, `zoom`,
  `workday`).
  A **disabled vendor is not part of the environment**: its roles are excluded from every active
  surface (role lists and detail, suggestions, auto-link, link creation, link summaries, the
  dashboard KPI, access-profile pickers, reviewer badges, the CSV export) and privileged
  inheritance is computed at read time (`effective_privileged`), so disabling and re-enabling
  need no re-sync. Disabling deletes nothing: roles, links, overrides and custom roles stay and
  return unchanged. `PATCH /api/catalog/vendors/{code}` (admin) toggles; enabling runs the
  vendor-scoped auto-link and audits `catalog.vendor_enabled {vendor, roles, privileged,
  links_created}`, disabling audits `catalog.vendor_disabled {vendor, roles, dormant_links}`.
- **CatalogRoleOverride**: tenant-level `privileged` override; shipped data is never edited.
- **Custom roles** live inside an enabled vendor with the native-role attributes:
  `POST /api/catalog/vendors/{code}/roles`, `PUT` / `DELETE /api/catalog/roles/{id}` (custom
  only; native → 403 `native_role_read_only`). Key = admin's slug, unique per vendor (409);
  privileged requires a reason (422); `privileged_basis = "custom"`; the loader never overwrites
  or retires a custom row; deleting cascades its links and audits `links_removed`. Every role
  payload and the CSV export carry `origin`.
- **EntitlementCatalogLink**: at most one catalog role per entitlement; `link_method`
  (auto/manual/pattern), `confidence`, `dismissed`. A link never downgrades `is_privileged` and
  fills an empty entitlement description from the vendor text.

## 4. Functional requirements

### F1 — Authentication & sessions

- **F1.1 Local login**: username + password (bcrypt), httpOnly session cookie (JWT or signed
  token), lockout after N failed attempts (default 5, 15 min).
- **F1.2 LDAP/AD pass-through auth (PTA)**: when an identity profile's `auth_mode=ldap`, a login
  attempt with that username binds to the configured directory **as the user** (resolve user DN by
  searching, then bind with the supplied password). Success issues a session; failure increments
  lockout. Service-account credentials are never used for user binds.
- **F1.3 Entra OIDC SSO**: `auth_mode=entra_oidc` — "Sign in with Microsoft" starts an OAuth 2.0
  authorization-code + PKCE flow against `https://login.microsoftonline.com/{tenant}/v2.0` (or
  configured authority). Validate ID token (issuer, audience, nonce, signature via JWKS), map the
  `preferred_username`/`email` claim to an identity, issue a session. Unknown users are rejected
  with a clear message (no auto-provisioning in v1) — configurable flag `auto_provision` may create
  a placeholder identity when explicitly enabled. Configuration is a DB-backed singleton edited in
  the admin UI (**Settings → Single sign-on**); the `SIA_ENTRA_OIDC_*` environment variables are the
  bootstrap fallback and lose precedence once a DB row is saved. SSO correlation matches the
  identity/user by UPN and email (case-insensitive), so a token whose UPN differs from its email
  still resolves the user created from the directory sync.
- **F1.4** `GET /api/auth/me`, `POST /api/auth/logout`, password change for local users.
- **F1.5** Admin bootstrap: first run creates `admin` from env (`SIA_BOOTSTRAP_ADMIN_PASSWORD`)
  or prints a one-time setup token. Setup page if no admin exists.

### F2 — Sources & connectors

Source lifecycle: create (wizard) → configure → **test connection** (fail-fast at save) → aggregate
(manual or scheduled) → inspect runs. Editing connector config re-validates. Secrets are
write-only: API returns `has_secret: true/false`, never the value.

- **F2.1 Delimited file**: upload CSV/TSV/XLSX (multipart, ≤ 50 MB) or point at a server-side file
  path (optional, off by default). Config: delimiter (`,` `;` `\t` `|`), has_header, columns
  (explicit names/renames), skip_lines, comment_char, encoding (utf-8 default), multi-value
  separator for entitlement columns, mapping of file columns → account fields (native_id,
  account_name, display_name, email, manager, department, entitlements[]). **Preview**: parse the
  first N rows and show the mapped result before saving. Each upload/sync replaces the snapshot
  (accounts missing from the new file are flagged, guarded by delete_guard_percent).
- **F2.2 LDAP/AD**: config `url` (ldap/ldaps), `host`, `port`, `use_tls`, `start_tls`, `tls_ca_pem`,
  `tls_verify` (transport security: LDAPS or StartTLS with certificate verification), `bind_dn`, `base_dn`,
  `scope` (subtree/one/base), `filter` (default `(objectClass=person)`), `page_size` (default
  1000, paged control), `account_attr` (sAMAccountName/uid/mail), `entitlements_attr` (memberOf),
  `group_base_dn?`, `group_filter?`. Fetch accounts with attributes; groups → entitlements;
  group membership → account_entitlements. Validate = service bind + 1-entry search.
- **F2.3 Entra**: config `tenant_id`, `client_id`, `domain` (e.g. contoso.onmicrosoft.com),
  `graph_base` (default `https://graph.microsoft.com/v1.0`), `page_size` (default 100),
  `include_groups` (default true), `group_types` filter. Secret = client secret. Sync: OAuth2
  client-credentials token (cached), `GET /users?$select=...` (paged via `@odata.nextLink`),
  `GET /groups` (paged), `GET /users/{id}/memberOf` or `GET /groups/{id}/members` for membership.
  Map: `userPrincipalName`→account_name/email, `displayName`, `givenName`, `surname`, `jobTitle`,
  `department`, `officeLocation`, `accountEnabled`; groups and app roles → entitlements.
- **F2.4 Web API (generic REST)**: config `base_url`, `auth` (`none`/`basic`/`bearer`/`api_key`/
  `oauth2_client_credentials`), auth params (token URL, client id, scope; or header name/value),
  `headers` (extra static), `accounts_endpoint`, `http_method`, `request_body?`,
  `pagination` (`none`/`limit_offset`/`cursor`/`next_link`), `page_size`, `limit_param`,
  `offset_param`, `cursor_param`, `next_link_path`, `record_path` (dotted/bracket JSONPath-lite,
  e.g. `data.items` or `$`), `field_map` (JSON: account fields ← response keys), `entitlements`:
  optional second endpoint + `entitlement_path`/`entitlement_name_field`, or an account field
  containing entitlement names (list or delimited string). Validate = HTTP call with mapped auth
  (or token fetch for oauth2). Sync = paged fetch, map records, upsert accounts/entitlements.
- **F2.5 Scheduler**: background worker enqueues due sources (one in-flight per source), claims
  with `FOR UPDATE SKIP LOCKED` semantics, fetches outside DB transactions, applies atomically,
  records a SyncRun + audit entry.
- **F2.6 SCIM 2.0 (RFC 7644)** — read-only. Config `base_url` (service root; `/Users` and
  `/Groups` are appended), `auth` (`bearer` / `basic` / `oauth2_client_credentials`, the same
  model as F2.4), `page_size` (default 100; `startIndex`/`count` paging, stop on a short page or
  when `startIndex + count >= totalResults`), `user_filter?` (a server-side SCIM filter, e.g.
  `userType eq "Employee"`), `group_membership` (`user_groups` — the user's `groups[]`, default —
  or `group_members` — each group's `members[]`), `entitlement_prefix` (default `scim:group:`),
  `include_inactive` (default true: `active=false` users are kept and flagged inactive; off =
  excluded), `timeout_seconds`, `allowed_hosts?`. Secret = the bearer token / basic password /
  OAuth2 client secret (write-only). Map: `userName`→account_name, `name.formatted`/`displayName`,
  work `emails[]`, `enterprise.manager`→manager, `enterprise.department`, `enterprise.employeeNumber`
  (kept in attributes), `title`, `addresses[work].locality`→location; groups → entitlements
  `{prefix}{displayName}`. Validate =
  `GET /Users?startIndex=1&count=1` + `GET /Groups?...` (a token fetch first for OAuth2). **SCIM
  groups are never privileged by rule** — the flag is a manual override or a catalog link
  (decisions.md). An empty directory is 0 accounts, not an error.
- **F2.7 Google Workspace** — Directory API, read-only. Config `subject_email` (the admin the key
  impersonates — domain-wide delegation), `domain?`, `customer_id` (default `my_customer`),
  `include_suspended` (default true: suspended users kept, flagged inactive), `include_archived`
  (default false), `fetch_roles` (default true), `page_size` (default 500, `nextPageToken`),
  `timeout_seconds`, `token_url` / `directory_base` (defaults = Google's), `entitlement_prefix`
  (default `google:`). Secret = the **whole service-account key file JSON** (write-only). Auth =
  an RS256 JWT assertion (`iss` = client email, `sub` = `subject_email`, `scope` = the read-only
  directory scopes, `aud` = token endpoint) exchanged for a cached access token, refreshed before
  expiry and once on a 401. Sync = `users`, `groups` + each group's `members`, optional `roles` +
  `roleAssignments`. Map: `primaryEmail`, `name.fullName`/`givenName`/`familyName`, `orgUnitPath`,
  `department`, `title`, `locations[area]`, manager from `relations[type=manager]`; `lastLoginTime`,
  `suspended`, `isAdmin`, `isDelegatedAdmin` and flattened `customSchemas.<Schema>.<field>` are
  persisted on the account (the identity profile exposes them). Entitlements `google:group:<email>`
  and `google:role:<name>`. **Privileged** = `isAdmin` or `isDelegatedAdmin` or an assigned
  privileged role (the super-admin role is built in); a sync never lowers the flag.
- **F2.8 HR feeds and presets**: the **HR feed (standard template)** is a delimited file source
  with a fixed column set (`employee_id, work_email, first_name, last_name, manager_email,
  department, job_title, location, country, employment_status, hire_date, termination_date`;
  sample: `docs/samples/hr-feed.csv`), a ready mapping, `work_email` as the correlation key and an
  authoritative identity profile at priority 10 (`department`, `title`, `location`, `manager`,
  `status` ← `employment_status`). `employment_status` drives the lifecycle: `active`, the leave variants
  (`leave`, `on_leave`, `parental leave`…) and the other employed statuses (`sabbatical`,
  `secondment`, `probation`) keep the identity active; anything else (`terminated`, `fired`,
  `dismissed`, `retired`, `inactive`…) marks it **inactive** (`terminated` for the three leaver
  words); an empty status leaves the identity untouched. **Presets** (`GET /api/sources/presets`,
  admin-only) pre-fill a **Web API** source for Workday RaaS (Custom Report) and SAP
  SuccessFactors (OData v2) — endpoint, mapping and paging only (`limit_offset` with `limit` /
  1-based `page` for Workday; the `odata_next_link` mode following `d.__next` for SuccessFactors);
  credentials are always entered by the operator and the shapes were validated against recorded
  fixtures, not a live tenant.
  All three connectors are **read-only**: no provisioning, no write-back to the source.
- **F2.9 Verified export schemas**: every role-catalog vendor ships a verified schema of its own
  user access export (`app/data/export_schemas/<vendor>.json`): how the export is produced, its
  file format and delimiter, confidence (`verified` / `partial` / `inferred` — `api_only`
  vendors document the canonical API object an operator saves to file), sources, and one entry
  per column with a description, a mapping hint and two flags — **entitlement** (values load
  into Entitlements) and **privileged** (implies entitlement). The files stage into
  `source_export_schemas` (migration seeds through the same loader as the app) and the staged
  copy is editable **by administrators only** (`GET/PUT /api/sources/export-schemas`,
  `POST …/{code}/reset`, `POST …/reload`; every write audited `source_export_schema.*`; PUT must
  match the staged column names exactly — descriptions and the two flags are the editable
  surface). The wizard's mapping step starts from a staged schema; the entitlements loaded from
  a privileged column are flagged `is_privileged` at aggregation (raise-only: never un-flags a
  connector or catalog-link decision). Privileged entitlements are carried into certifications,
  role certifications and the risk engine's privileged-exposure signal.

### F3 — Aggregation & correlation

- Snapshot apply: upsert accounts by `(source, native_id)`, upsert entitlements by
  `(source, name)`, replace account_entitlements per account, update `last_seen_at`. Missing
  accounts (in DB, not in snapshot) are marked `is_active=false` (flagged, never deleted) — and the
  whole run aborts before applying if `missing/total > delete_guard_percent`.
- Correlation: after apply, for each unlinked account evaluate the source's ordered criteria
  (`account_attr == identity_attr`, case-insensitive default). First match links. Existing links
  are never rewritten by sync (only manual relink or config change + re-run).
- **Delta aggregation (Phase O2, directory connectors)**: instead of re-fetching a full snapshot
  every run, a delta run fetches only changed/added/removed records and merges them into the
  previous full snapshot so the apply path is unchanged. Entra uses the Microsoft Graph
  `/users/delta` + `/groups/delta` query with a stored `@odata.deltaLink` (`@removed` tombstones
  feed the deletion guard, never a silent delete; an expired link / `resyncRequired` falls back to
  a full read). LDAP uses Active Directory's DirSync control (OID `1.2.840.113556.1.4.841`, cookie
  watermark) when advertised, else a `modifyTimestamp` / `uSNChanged >= watermark` high-water filter
  over the existing connection plus a cheap id-only read to diff removals. `delta_enabled` defaults
  on for Entra, off for LDAP; editing the connector config/secret or the explicit "force full sync"
  action resets the stored state so the next run is full. Per-run `records_fetched` /
  `records_changed` / `delta` / `full` counters make a delta run visibly smaller. Optimized
  aggregation (full read, fewer writes) is orthogonal: the write path is shared and unchanged.
- Identities: if the source is authoritative with an identity profile, upsert identities from
  accounts via `attribute_mappings`; create missing identities, update mapped attributes.
- **Inactive accounts (Phase O)**: a connector that sees a disabled/suspended user keeps the
  account and sets `is_active=false` (SCIM `active=false` when `include_inactive`, Google
  `suspended=true` when `include_suspended`); the account is never deleted and never counts as
  missing. Missing-from-snapshot accounts are flagged the same way (above).
- **HR leaver semantics (Phase O)**: when an authoritative HR source's profile maps `status` ←
  `employment_status`, the identity's `lifecycle_state` / `is_active` follow the mapping in F2.8
  on every sync and on a precedence recompute; a leaver keeps their accounts and entitlements
  history (campaigns, overrides and tasks still see them) but is inactive for new access.
- **Privileged flags (Phase O)**: SCIM groups are never privileged by rule; Google accounts are
  privileged when `isAdmin`/`isDelegatedAdmin` or an assigned privileged role. A sync never
  lowers `is_privileged` on an entitlement or account — only an explicit override can.
- Manual relink: `POST /api/accounts/{id}/link {identity_id}` and unlink. Uncorrelated accounts
  view with filters.
- Sync history page per source: runs with stats, duration, error, expandable log lines.

### F4 — Identity profiles

CRUD + priority ordering. Marking a source authoritative requires/creates its profile. Attribute
mappings with a fixed transform set (`none`, `lower`, `upper`, `trim`). `auth_mode` and
`auth_source` (for PTA) configured here. Identity list: search, filter by lifecycle state/source,
detail view with accounts, entitlements, access profiles, manager, timeline (audit).

### F5 — Access model

Entitlements: list per source, search, privilege toggle, details (holders). Access profiles: CRUD,
pick entitlements from one source, assign/unassign to identities (manual in v1), view holders.

### F6 — Governance (campaigns)

Create campaign (name, scope: all sources or selected; reviewer: identity; due date) → generate
items (one per identity × entitlement in scope, or per access profile — keep it per-entitlement)
→ reviewer sees their queue → approve/revoke with mandatory comment on revoke → campaign completes
when all items decided → report (CSV). Dashboard shows campaign health.

### F7 — Audit & administration

- Audit every state change (login, source create/update, sync run, link/unlink, campaign/decision,
  profile change). Hash chain + verify endpoint + CSV export.
- Roles: `admin` (everything), `auditor` (read-only + campaigns view), `reviewer` (own reviews +
  own profile). Enforced server-side.
- Settings page: app name, session lifetime, scheduler toggle, bootstrap password change.

### F8 — UI/UX

**Design language**: modern, calm, data-dense. Tailwind CSS; Inter-ish system stack; 8px radius
cards; subtle borders (`slate-200` / `slate-800`); accent indigo→violet gradient used sparingly;
light + dark themes (default follows system, toggle persisted); lucide-react icons; recharts for
charts. No purple-gradient-everywhere kitsch.

**App shell**: left sidebar (collapsible, 240px) + top bar (breadcrumb/page title, search, theme
toggle, user menu). Sidebar groups:
- *Overview*: Dashboard
- *Identity*: Identities, Identity Profiles
- *Sources*: Sources, Sync Runs (global), Uncorrelated Accounts
- *Access*: Entitlements, Access Profiles
- *Governance*: Campaigns
- *Compliance*: Audit Log
- *Admin*: Users & Roles, Settings

**Key screens**:
1. **Dashboard**: KPI cards (identities, sources, accounts, uncorrelated, campaigns due), 30-day
   sync activity chart, latest sync runs table, top entitlements by holders, uncorrelated callout.
2. **Sources**: card grid (type icon, name, last sync status dot, schedule, account/entitlement
   counts) + table view. Source detail = tabs: Overview, Schema & Mapping, Correlation, Sync
   (history + run now), Settings.
3. **Source wizard** (5 steps, progress dots): Type → Connection → Schema/Mapping → Correlation →
   Review & Test. Per-type forms with inline validation and "Test connection" at the end.
4. **Identities**: table (avatar initials, name, username, email, state, accounts count) + detail
   drawer/page: profile card, accounts by source, entitlements (with privileged badges), access
   profiles, audit timeline.
5. **Entitlements**: filterable table (source, type, privileged, holders count) + detail drawer.
6. **Campaigns**: list with progress bars; campaign detail = reviewer queue with approve/revoke
   actions, comment modal, progress stats.
7. **Audit**: filterable table + "Verify chain" button showing OK/FAILED; CSV export.
8. **Login**: split layout — left brand panel (gradient, product promise), right form. Directory
   & Microsoft SSO buttons shown when configured.

**Quality bar**: loading skeletons, empty states with a call to action, error boundaries, keyboard
accessibility, responsive to 1280px (desktop-first, usable at 1024), consistent toasts.

### F9 — SaaS role catalog (Phase F)

- Shipped catalog of the built-in roles of common SaaS/cloud platforms (Microsoft Entra ID first,
  then Google Workspace, Okta, GitHub, Slack), each with the vendor's description, a category and
  tier, and a **privileged flag that is explainable** (`privileged_basis` + detail). Data is
  versioned, source-linked and dated; it is refreshed by re-seeding, never by runtime calls.
- Entitlements link to catalog roles automatically (connector-provided key, exact name) or through
  admin naming patterns and manual links. A linked entitlement inherits the privileged flag (never
  downgraded) and a description when it has none.
- The catalog is shown where decisions are made: entitlement detail, certification items, access
  profiles, the dashboard. Tenant overrides never edit shipped data.
- Licensing: vendor descriptions verbatim only where the terms permit (CC BY 4.0 with
  attribution); otherwise a short summary with the source link.

### F10 - Email & notifications (Phase G)

- One settings modal configures any SMTP setup: provider presets that pre-fill fields, custom
  mode with connection security (none / STARTTLS / implicit TLS), authentication (none / password
  / OAuth2 client credentials), write-only secrets, TLS verification with optional CA, from/reply-to,
  HELO, timeout, headers, dev sink; test connection and test message from the same modal.
- Settings persist in the database (singleton) or come from the environment (read-only in the UI).
- A durable outbox delivers with retries/backoff, dedupe, a delivery log and resend; the scheduler
  pumps it. Certification notifications go by mail (launched, reminders, overdue/escalation,
  completed, cancelled) through a generic `notify()` path later phases reuse.
- Internal relay hosts and private IPs are allowed by design for SMTP; secrets never appear in
  errors, logs, audit details or the outbox.

### F11 - Governance routing, reviewer independence, remediation and access requests (Phase H, two runs)

Owner requirements (2026-12-24): routed notifications with action links that repeat at a
configurable frequency until acted upon; who/what/when/why configurable with strong seeded
defaults; self-approval impossible by default and overridable only through a separate approval;
SailPoint's vocabulary for "who" (manager, source owner, technician); authoritative precedence
as a global tie-breaker where the top source supplies all identity attributes.

- **Authoritative precedence**: an ordered list of authoritative sources (drag-and-drop modal with
  impact preview); an identity's attributes and manager come from the top authoritative source in
  which it has an account; provenance is stored per identity and recomputed without re-syncing when
  the order changes. Managers can be set by hand (locked) in the Identities modal; sources have an
  **owner** and a **technician** (the technical contact responsible for access changes).
- **Notification policies** (seeded defaults, editable): per event â€” enabled, repeat every N
  minutes/hours/days/weeks/months while nobody acts, maximum repeats, escalation to administrators,
  subject and intro text with placeholders â€” delivered in-app (bell) and by email with the action link.
- **Reviewer independence**: a reviewer never decides their own access (administrators included);
  such items are auto-reassigned to the manager or locked until an administrator approves a
  **self-approval override** (never for themselves). Reviews and approvals can be **reassigned** to
  the manager, technician, source owner or another identity (never the person under review), with a
  mandatory reason, notification and audit entry.
- **Remediation tasks**: every revoke opens a task for the technician (fallback source owner,
  administrators) with what to remove; closed by the technician or **verified by the next sync**;
  "still present after sync" is surfaced. **Access requests** for access profiles follow the same
  routing (manager / source owner / technician / administrator / other), in parallel approvals,
  with locked self-approval rows; an approved request becomes a **grant task** closed by hand or by
  sync detection. No write-back anywhere; every change is audited and exportable for SOX / ISO
  27001 / SOC 2 / NIST / PCI evidence.

### F12 - Policies & risk signals (Phase I)

- Separation-of-duties policies pair two sets of access (entitlements, access profiles, catalog
  roles). The engine evaluates identities, records violations with evidence after every sync and
  on demand, and **prevents** new ones: access requests and manual profile assignments that would
  create a violation are blocked or flagged for the approver. Acknowledge/resolve are bookkeeping
  only — there is no auto-remediation.
- Risk signals per identity — dormant accounts, privileged exposure, service accounts (privileged
  or dormant), leavers with active access — rolled into an explainable 0–100 score and level.
  Thresholds, weights, service-account patterns and the per-source last-activity attribute are
  configurable; signals are only as fresh as the last sync.

## 5. Connector config reference (JSON shapes)

```jsonc
// delimited_file
{ "delimiter": ",", "has_header": true, "encoding": "utf-8", "skip_lines": 0,
  "comment_char": "#", "multi_value_sep": ";",
  "columns": ["id","name","email","manager","department","groups"],
  "mapping": { "native_id": "id", "account_name": "name", "display_name": "name",
               "email": "email", "manager": "manager", "department": "department",
               "entitlements": ["groups"] } }

// ldap (LDAPS). For StartTLS instead: "url": "ldap://dc01.corp.example:389", "start_tls": true,
// optionally "tls_ca_pem": "<path or inline PEM>"; "tls_verify" defaults to true.
{ "url": "ldaps://dc01.corp.example:636", "bind_dn": "cn=svc-iam,ou=svc,dc=corp,dc=example,dc=com",
  "base_dn": "dc=corp,dc=example,dc=com", "scope": "subtree",
  "filter": "(&(objectClass=person)(objectCategory=person))",
  "page_size": 1000, "account_attr": "sAMAccountName", "entitlements_attr": "memberOf",
  "group_base_dn": "ou=Groups,dc=corp,dc=example,dc=com",
  "group_filter": "(objectClass=group)" }

// entra
{ "tenant_id": "...", "client_id": "...", "domain": "contoso.onmicrosoft.com",
  "graph_base": "https://graph.microsoft.com/v1.0", "page_size": 100,
  "include_groups": true, "group_types": ["Security","Microsoft365","Unified"] }

// web_api
{ "base_url": "https://api.example.com", "auth": { "type": "bearer", "token_env": "..." },
  "headers": { "X-Client": "simplified-iam" },
  "accounts": { "endpoint": "/v1/users", "method": "GET", "record_path": "data.items",
                "field_map": { "native_id": "id", "account_name": "login", "email": "email",
                               "display_name": "name", "department": "department.name",
                               "is_active": "enabled" } },
  "entitlements": { "source": "account_field", "field": "roles", "separator": "|" },
  "pagination": { "type": "limit_offset", "page_size": 100, "limit_param": "per_page",
                  "offset_param": "page" } }
```

## 6. Architecture

| Layer | Choice |
|---|---|
| API | FastAPI, Python 3.12, Pydantic v2, SQLAlchemy 2 (async) |
| DB | SQLite (aiosqlite) default; PostgreSQL supported via `SIA_DATABASE_URL` |
| Migrations | Alembic |
| Auth | passlib[bcrypt]; PyJWT for OIDC; ldap3 for directory bind |
| HTTP | httpx |
| Files | openpyxl (xlsx), python-multipart |
| Frontend | React 18 + TypeScript + Vite + Tailwind CSS + lucide-react + recharts, react-router |
| Tests | pytest + httpx (backend, SQLite), vitest optional; `tsc -b` + `vite build` as frontend gate |
| Packaging | `docker compose up` (app + optional Postgres) and plain `uv`/`npm` dev flow |

**Containers (dev)**: `simplified-iam-app` (FastAPI serving built SPA), `simplified-iam-db`
(postgres:16 optional profile). SQLite for zero-config runs.

**Background workers** (inside the app process, asyncio): scheduler tick every 30 s — enqueue due
sources, claim one run, fetch outside transaction, apply in one transaction, write SyncRun +
audit. Same lockout/duplicate protection via partial unique index.

**Request flow**: SPA → `/api/*` (same origin) → session cookie → RBAC → transactional write +
audit. Exports stream CSV.

## 7. API sketch

```
POST /api/auth/login {username,password}            POST /api/auth/logout
GET  /api/auth/me                                    POST /api/auth/change-password
GET  /api/auth/entra/login?redirect=...              GET /api/auth/entra/callback
POST /api/setup (first-run admin)
CRUD /api/sources  (+POST /api/sources/{id}/test, /sync, GET /syncs)
POST /api/sources/{id}/upload (delimited file)       GET /api/sources/{id}/preview
GET  /api/syncs (global)                             GET /api/sources/{id}/uncorrelated
CRUD /api/identities (+/import, /export)             GET /api/identities/{id} (detail)
POST /api/accounts/{id}/link|unlink                  GET /api/accounts (filters)
CRUD /api/entitlements (+stats)                      CRUD /api/access-profiles
CRUD /api/campaigns (+/start, /items, /decide)       GET /api/reviews/queue
GET  /api/audit (+/verify, /export)                  CRUD /api/users, GET/PUT /api/settings
GET  /api/dashboard                                  GET /api/health
```

## 8. Security requirements

- Passwords bcrypt (cost ≥ 12); constant-time verify.
- Session cookie: httpOnly, SameSite=Lax, Secure in prod; configurable lifetime.
- Secrets write-only; never in responses, logs, or audit details (mask).
- OIDC: state + nonce + PKCE; validate iss/aud/exp/signature.
- LDAP: user PTA binds use the user's own credentials; service account only for sync.
- LDAP transport: LDAPS or StartTLS (`start_tls`) with certificate verification (`tls_ca_pem`,
  `tls_verify` default true); a StartTLS failure never falls back to plaintext; a user bind is never
  sent on a non-upgraded connection; plaintext LDAP is rejected in production unless
  `SIA_LDAP_ALLOW_PLAINTEXT=true`.
- RBAC on every route; audit on every write; audit chain tamper-evident.
- SSRF guard for every user-supplied outbound URL (Entra authority/Graph base, OIDC discovery
  document, provider-published `jwks_uri`, Web API base_url): require `https`, refuse loopback /
  private / link-local / CGNAT / IPv4-mapped targets unless `SIA_ALLOW_PRIVATE_URLS=true`; refuse
  hosts with any non-public record, and refuse unresolvable hosts.
- Upload limits (50 MB) and content-type sniffing; filenames sanitized.
- Rate-limit login attempts (in-memory, per-IP+username).

## 9. Non-goals

**v1 (phases A–E):** provisioning/write-back, SAML SSO, password management/MFA integrations, delta
aggregation, workflow engine, custom rules, AI features, multi-tenancy, SCIM server.

**F–J:** provisioning/write-back stays out of scope ("not yet" — owner's decision, 2026-12-24);
live SaaS discovery through vendor OAuth APIs (the catalog is shipped data); everything else on
the v1 list unchanged.

## 10. Acceptance criteria (definition of done)

A phase is done when **all** hold:

1. `uv run pytest -q` green (backend), no skipped core paths; new features have tests.
2. `npm run build` green (frontend: `tsc -b && vite build`).
3. `docker compose up -d --build` boots healthy; login works end-to-end.
4. Every acceptance item in the phase brief is demonstrably true (screenshots or API checks).
5. `git status` clean; commit history coherent; CHANGELOG.md updated.
6. README updated (setup, features, config reference).

## 11. Roadmap

| Phase | Scope | Brief |
|---|---|---|
| **A** | Scaffold, auth (local), core domain, delimited-file source, aggregation + correlation, identities, entitlements, dashboard, UI shell + wizard | docs/briefs/phase-a.md |
| **B** | LDAP/AD connector sync + PTA login; StartTLS/LDAPS transport security; identity profiles auth wiring; UI | docs/briefs/phase-b.md |
| **C** | Entra connector sync + OIDC SSO; UI | docs/briefs/phase-c.md |
| **D** | Generic Web API source (auth types, pagination, mapping, entitlements); UI | docs/briefs/phase-d.md |
| **E** | Campaigns, access profiles, audit UI, polish, docs, release prep | docs/briefs/phase-e.md |
| **F** | SaaS role catalog + explainable privileged classification (Entra directory-role ingestion, entitlement links, overrides) | docs/briefs/phase-f.md |
| **G** | Email: SMTP integration (one settings modal for any provider), notification outbox with retries, certification notifications | docs/briefs/phase-g.md |
| **H** | Governance foundation & access requests: authoritative precedence (drag-and-drop), manager/source owner/technician mappings, notification policies with repeating reminders, reviewer independence with overrides, reassignment, remediation tasks; access requests & approvals with grant tasks (0.8.0, 0.9.0) | docs/briefs/phase-h.md (run 1, 0.8.0), docs/briefs/phase-h2.md (run 2, 0.9.0) |
| **I** | Policies: separation of duties, violations, preventive checks; risk signals (dormant accounts, privileged exposure, service accounts) | docs/briefs/phase-i.md |
| **J** | Governance automation (campaign templates, recurrence, reminders/escalation), scheduled reports, production readiness (Postgres live, multi-worker, backup/upgrade, metrics, hardening) — 1.0.0 | docs/briefs/phase-j.md (run 1, 0.11.0), docs/briefs/phase-j2.md (run 2, 1.0.0) |
| **M** | Business roles (bundles of access profiles across sources + owner + attribute-rule ∪ manual membership), birthright requests (auto-approved for non-privileged bundles, routed for privileged), role certification (keep/remove over a role's membership), co-occurrence suggestions (descriptive) — 1.6.0 | docs/briefs/phase-m.md |
