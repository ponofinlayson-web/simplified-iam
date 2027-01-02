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

[![CI](https://github.com/ponofinlayson-web/simplified-iam/actions/workflows/ci.yml/badge.svg)](https://github.com/ponofinlayson-web/simplified-iam/actions/workflows/ci.yml)

## Documentation

The documentation site lives in [`docs/site/`](docs/site/README.md) (Mintlify). Until it is
deployed, the pages are readable as MDX in the repository:

- [Introduction](docs/site/introduction.mdx) — what it is, who it is for, concepts, feature tour.
- [Getting started](docs/site/getting-started/install.mdx) — Docker Compose, first boot, the
  10-minute quickstart, configuration, upgrade, backup.
- [Sources and connectors](docs/site/sources.mdx) — delimited file, LDAP / Active Directory,
  Microsoft Entra ID, Web API.
- [Identities](docs/site/identities.mdx) · [Governance](docs/site/governance.mdx) ·
  [Role catalog](docs/site/role-catalog.mdx) · [Email and notifications](docs/site/email.mdx) ·
  [Administration](docs/site/admin.mdx).
- [Reference](docs/site/reference/rest-api.mdx) — REST API (generated OpenAPI), environment
  variables, the RBAC matrix, the screenshot index, the changelog.
- [Contributing](docs/site/contributing/development.mdx) — development setup, the gates,
  definition of done, reporting issues.
- **Website**: the marketing site for simplified-iam.com lives in [`www/`](www/README.md) —
  Astro 5 + Tailwind, static, Cloudflare Pages-ready (`cd www && npm ci && npm run build`).

Engineering documents (not part of the public site):

- [Product specification](docs/SPEC.md) — domain model, features, architecture, API, security.
- [SailPoint IdentityNow research](docs/research/sailpoint-identitynow-research.md) — the domain
  study behind the design.
- [Admin guide](docs/admin-guide.md) — setup, first source, correlation, audit.
- [Decisions](docs/decisions.md) — notable choices with rationale.
- [Changelog](CHANGELOG.md)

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
- **Microsoft Entra ID** — aggregate users, groups, memberships and app-role assignments from
  Microsoft Graph with a client-credentials app registration (paged `@odata.nextLink`, one retry
  on `429`, disabled accounts land inactive, app roles named per resource). Identity profiles can
  use Entra for **single sign-on**: authorization-code flow with PKCE, httpOnly signed state
  cookie, JWKS-verified ID token (signature, issuer, audience, expiry, nonce), claim-based
  identity resolution and optional auto-provisioning.
- **Generic Web API** — connect any REST API that returns JSON as a source, no code required:
  five auth types (none, basic, bearer, API key header, OAuth2 client credentials with token
  caching), static headers, five pagination strategies (none, limit+offset, cursor, next link,
  OData next link), JSONPath-lite record extraction, a field map, and entitlements from an
  account field with an optional catalog endpoint. A live **Test configuration** preview shows mapped rows before you
  save, and the base URL plus every followed link pass the same SSRF guard as every other
  connector.
- **SCIM 2.0** — read users, groups and memberships from any identity provider that publishes
  the standard SCIM API (RFC 7644): bearer, basic or OAuth2 client-credentials auth,
  `startIndex`/`count` paging, a server-side user filter, membership from the user's `groups[]`
  or each group's `members[]`, the enterprise extension (department, manager, employee number),
  inactive users kept and flagged. Groups become entitlements and are **never** marked privileged
  automatically — you mark the ones that matter. Read-only.
- **Google Workspace** — read the Admin SDK Directory API through a service account with
  domain-wide delegation (RS256 assertion → token, cached and refreshed): users, groups,
  memberships and admin roles; suspended users kept and flagged inactive; `lastLoginTime`,
  `orgUnitPath`, `isAdmin` and custom-schema fields persisted on the account. **Privileged** =
  super admin, delegated admin or an assigned privileged role. The key file is a write-only
  secret. Read-only.
- **HR feeds and presets** — a one-click **HR feed (standard template)** quick-start (fixed
  columns, `work_email` correlation, an authoritative identity profile for department / title /
  location / manager) whose `employment_status` drives the lifecycle: leavers become inactive,
  never deleted. Admin-only **presets** pre-fill a Web API source for Workday RaaS and SAP
  SuccessFactors (endpoint, mapping, paging — never credentials).
- **Verified export schemas** — for every role-catalog vendor (24), the exact shape of the
  vendor's own user access export (CSV/XLSX or the canonical API output), each column described,
  staged per tenant and editable by administrators: descriptions, entitlement columns (they load
  into Entitlements) and privileged flags (privileged access flows into certifications and risk).
  The source wizard starts from them; the research record with sources lives in
  `docs/research/vendor-access-export-schemas.md`.
- **Delta aggregation (directory sources)** — Entra ID and LDAP sources can re-sync with only the
  records the directory reports changed instead of a full snapshot: Entra follows the Microsoft
  Graph `/users/delta` + `/groups/delta` query with a stored `@odata.deltaLink` (`@removed`
  tombstones feed the deletion guard, an expired link / `resyncRequired` falls back to a full
  read), LDAP uses Active Directory's DirSync control when advertised or a `modifyTimestamp` /
  `uSNChanged` high-water filter plus an id-set diff to spot removals. On by default for Entra,
  opt-in for LDAP; a **Force full sync** action (or any connector config/secret edit) resets the
  stored state. A delta run merges the changed subset into the previous snapshot so the apply /
  correlation path is unchanged, and per-run `records_fetched` / `records_changed` counters make
  a delta run visibly smaller.
- **SaaS role catalog** — a shipped, versioned catalog of the built-in roles of **twenty-four
  vendors** (Microsoft Entra ID, Google Workspace, Okta, GitHub, Slack, Atlassian, GitLab,
  Datadog, Zendesk, AWS IAM job functions, Oracle Integration Cloud, Oracle EPM, Oracle Cloud
  Infrastructure (OCI) IAM, Oracle Fusion Cloud Applications, Salesforce, ServiceNow, Snowflake,
  MongoDB Atlas, Confluent Cloud, Databricks, Cloudflare, HubSpot, Zoom, Workday; 379 roles, five
  vendors enabled by default and the rest one click away) with vendor description, category, tier, source link and review date, and an
  **explainable privileged flag**: a visible include/exclude sensitive-action rule set
  (Microsoft `isPrivileged` semantics), a vendor-marked basis, a small curated set with
  rationales and tenant-defined **custom roles**. Admins **enable vendors per tenant** (a
  disabled vendor is out of every list, suggestion, KPI and export — no re-sync, nothing
  deleted), **add custom roles** with the native-role attributes, and override a role for their
  tenant without touching shipped data. Entitlements link to catalog roles by connector key or
  exact name, through tenant naming patterns whose matches are **suggestions only** (preview →
  pending → accept / dismiss), or by hand; a linked entitlement inherits the privileged flag
  (never lowered) and a description when it has none. The catalog surfaces where decisions are
  made: the **Role Catalog** page, entitlement detail/list, certification items, access profiles
  and the dashboard.
- **UI** — React + Tailwind, light and dark themes, tables with sort/search/pagination, drawers,
  toasts, skeleton loading, empty states, 404 and error boundaries.

### Available in Phase F2

- **Ten vendors, per-vendor enablement** — the catalog grows to ten vendors (Atlassian, GitLab,
  Datadog, Zendesk and AWS IAM job functions join Entra ID, Google Workspace, Okta, GitHub and
  Slack; 250 roles). The five new vendors ship **disabled**: an administrator enables one from
  **Available vendors** (confirmation with the role and privileged counts; the roles are imported
  and naming-pattern suggestions run for that vendor) and can disable any vendor again. A
  disabled vendor is out of every list, suggestion, dashboard KPI and CSV export, computed at read
  time — **no re-sync** — and nothing is deleted: links, overrides and custom roles return
  unchanged on re-enable. Entitlements whose privilege rested on a disabled vendor's role show an
  amber **dormant** badge instead of silently losing or keeping an unexplained flag. Both
  toggles are audited (`catalog.vendor_enabled` / `catalog.vendor_disabled`).
- **Custom roles** — inside an enabled vendor, admins define roles the vendor does not ship
  (name, key, description, category, tier, default, source URL, key/value attributes) with the
  same **explainable privileged flag** (a reason is required) and the same linking. Custom roles
  carry a **Custom** badge with Edit / Delete (the delete confirmation shows the linked count);
  shipped roles stay read-only apart from the override, and a catalog refresh never touches a
  custom role.

### Available in Phase G (v0.7.0)

- **Email settings, one modal** — configure any SMTP setup in a single modal: provider presets
  that only pre-fill (Microsoft 365, Gmail, Google Workspace relay, Amazon SES, SendGrid, Mailgun,
  Postmark, Brevo, Zoho, Yahoo/AOL, a self-hosted relay, local Mailpit), connection security
  (none / STARTTLS / implicit TLS), authentication (none / password / OAuth2 client credentials),
  a **write-only** secret, from/reply-to, TLS verification with an optional CA, HELO, timeout,
  extra headers and a dev sink. **Test connection** runs step by step (DNS, connect, TLS,
  authentication, close) without sending; **Send test email** reports the Message-ID. The
  configuration is **persisted in the database** and can alternatively come from `SIA_SMTP_*`
  environment variables (read-only in the UI, still testable; **Reset to environment** hands
  control back).
- **Durable outbox** — every notification is a row in `email_messages`, pumped by the scheduler
  with exponential backoff (`1, 5, 15, 60, 240` min, `failed` after 6 attempts), a
  compare-and-set claim so two workers never send the same row, dedupe keys, skip reasons
  (including an honest `skipped` for the dev sink), a delivery log with filters, a detail drawer
  (sandboxed HTML preview, text, redacted context) and **Resend**.
- **Certification notifications by mail** — campaign launched (one per reviewer), reminders
  before the due date, overdue with optional admin escalation, completed and cancelled (to the
  creator). Templates share a layout with the app name and a link back to the campaign, and
  always include a plain-text alternative.

### Available in Phase H (v0.8.0)

- **Authoritative precedence** — when several sources are authoritative for identities, a
  drag-and-drop order breaks ties and **the top source supplies all identity attributes** (strict
  top-wins, never a field-by-field merge). The modal shows a live impact preview (how many
  identities change their attribute source / manager, and the value changes); **Apply order**
  saves and recomputes in one step. Every identity keeps a **provenance** card (which source
  supplied what); a manager set by hand is **locked** until unlocked.
- **Managers, source owners and technicians** — the "who" of governance is mapped in one place
  each: the manager in the Identities modal (or from the top authoritative source), the owner and
  technician on each source's Settings, and a default technician in **Settings → Routing**, which
  also holds the ordered routes per action (revoke `technician → source owner → administrator`,
  approvals, fulfilment) and the independence toggles.
- **Certification independence** — a reviewer never certifies their own access: items about the
  reviewer are auto-reassigned to their manager at generation; with no manager they are **locked**
  and deciding is refused (403) for the reviewer *and* for an admin who is the reviewee. An
  **override** needs a reason and the approval of a **different** administrator; the decision
  carries `override_id`. Reviews can be **reassigned** to the manager / technician / source
  owner / another identity with a reason — never to the person under review — with notification,
  history and audit.
- **Remediation tasks** — every revoke opens a task for the technician (fallback source owner,
  then admins; the route used is recorded), with the reviewer's reason as evidence and an email
  link. The technician marks it done (the identity cannot); the next sync **verifies**: access
  gone → `detected` / `verification=removed`; still held → `verification=still_present` and the
  assignee is told. No write-back. Admin list with counts, per-identity **My tasks**, CSV export,
  dashboard KPIs.
- **Notification policies** — who / what / when / why per event, **seeded with strong defaults**
  (pending review every 7 days, overdue daily with admin escalation, remediation every 3 days,
  override approvals every 2 days, one-shot reassignment / verification mails). Repeat every N
  minutes / hours / days / weeks / months with calendar month arithmetic, max repeats,
  escalation after N, close on action, per-campaign override, templates with placeholders, reset
  to defaults, and an in-app **bell**. `GET /api/notifications/states` proves the follow-up.

### Access requests (Phase H run 2, v0.9.0)

- **Request access** — from **My Access**, **Access Profiles** or the profile drawer: a searchable
  picker of requestable profiles (source, entitlement count, privileged / catalog badges), "for me"
  or "for someone else" (a manager's own reports when `allow_on_behalf` is on), a justification
  when required, and a live **routing preview** ("Alice Anderson (manager) and Frank Fisher
  (source owner) will approve by email"; an amber note when you are an approver yourself). The
  service refuses an inactive identity or profile, a duplicate open request (`409`), a profile the
  identity already holds (`409`), more than the cap of open requests (`400`) and a missing
  justification when one is required.
- **Approvals in parallel, strictly independent** — the route comes from the profile (Manager ·
  Manager + source owner · Source owner · Technician · Custom with an "other" identity; null =
  the default route) and the **recipient and the requester never approve themselves**: such a
  row is created `locked` and a **self-approval override** is opened for the administrators; the
  request waits as **waiting for override** until an admin approves (the row unlocks) or rejects
  (the row is skipped; with `fallback_to_admins` an administrator row takes over, else the
  request is rejected). Any rejection rejects the request; when the last row is approved the
  request is **approved** and a **grant task** opens for the technician (or an administrator).
- **Reassign, comments, cancel** — an approver or an admin hands a pending row to another person
  (manager / source owner / technician / other identity; never the recipient or requester) with a
  required reason — a locked row can be reassigned instead of overridden. Comment threads on every
  request. The recipient/requester cancels while open, an admin before fulfilment; open rows are
  skipped and overrides closed.
- **Grant fulfilment, verified** — the technician's task page shows **What to grant** with a
  checklist and the requester's justification; **Mark access granted** closes the request as
  `fulfilled`; the next **sync detects** the grant when the recipient holds every entitlement of
  the profile (a partial hold leaves the task open). The recipient can never close their own
  grant (403).
- **Notifications** — approver and technician reminders through the Phase H policies (first
  notice, repeats at the configured frequency, close on decision / fulfilment / cancel) plus
  one-off approved / rejected / cancelled / fulfilled mails to the recipient, every one with a
  deep link.
- **Pages** — **My requests** (list with status badges, step bar, approvals history, fulfilment
  box), **Approvals** (cards with Approve / Reject / Reassign, the locked "Request override"
  state, admin tabs All pending / Overrides / Locked), the admin **Access requests** page (KPI
  chips, filters, table, drawer with timeline), the grant task page and the routing settings
  card's request defaults. Screenshots `100-…` to `111-…`, captured by
  `scripts/phase_h2_screenshots.py`.

### Available in Phase J (v0.11.0)

- **Campaign templates** — reusable certification campaigns with a fixed reviewer or "each
  manager reviews their own team" (grouped by manager, one campaign per manager, orphans to the
  fallback reviewer), a due-in-days window, reminders, and a due-date action (`none` /
  `auto_approve` / `escalate`). Recurrence (`none` / weekly / monthly / quarterly / yearly) with
  a pure next-run computation and idempotent runs (unique `scheduled_for`); disable to stop
  future runs without touching running campaigns.
- **Due-date actions** — a campaign past its due date can auto-approve its pending items once
  (`decided_by = "system:auto-approve"`, audited, then complete) or escalate to admins even when
  the global escalation toggle is off.
- **Scheduled reports** — six built-in governance reports, exportable on demand to a CSV or
  scheduled (`daily` / `weekly` / `monthly`) to recipients by email with a download link (no
  attachments); retention sweeps runs and files older than `report_retention_days`.
- **One scheduler** — a registry of leased jobs (`sync_due`, `email_pump`, `notification_scan`,
  `templates_due`, `reports_due`, `cancel_stale_runs`, `report_retention`), each isolated in its
  own session so a failure never stops the others, with a Settings → Scheduler health card.

### Available in Phase J run 2 (v1.0.0)

- **Postgres, fully supported** — Postgres is the production database (SQLite stays the default
  for a single-machine install). The whole test suite runs on either via `SIA_TEST_DATABASE_URL`;
  migrations apply from every earlier revision on both; asyncpg runs in `READ COMMITTED` with
  connection pooling and `pool_pre_ping`.
- **More than one app process** — a migration lock, a dedicated scheduler `worker` service
  (`compose.worker.yml`) and `--scale app=2` for the API. The leased scheduler, the sync claim and
  the outbox claim keep every row single-owner across replicas.
- **Secrets encrypted at rest** — AES-256-GCM for connector credentials, the SMTP password and the
  OAuth2 client secret, keyed by `SIA_SECRET_KEY`; legacy plaintext is re-encrypted on boot and a
  rotation tool re-keys without data loss.
- **Backup, restore, upgrade** — `scripts/backup.sh` / `scripts/restore.sh` with a manifest and
  checksums for both databases, documented in the admin guide; forward-only migrations with
  upgrade notes.
- **Metrics** — `GET /metrics` (Prometheus text exposition) with bounded request labels and
  scrape-time gauges, optionally behind a bearer token.
- **Hardening and readiness** — security headers on every response, production-mode validations
  that refuse to start when a secret / trusted host / real password is missing, a 12-character
  password minimum, and a Settings → **Production readiness** card scoring twelve checks with a
  `deploy/Caddyfile` for automatic HTTPS.

### Email templates & notification rules (Phase K, v1.1.0)

- **Role variables** — templates address and name the people in an event: reviewer, manager,
  source owner, technician, requester, approver(s), decider and assignee, each with `_name` /
  `_email` variants, resolved from the event's reference (campaign item, remediation task,
  override, access request). A missing `*_name` renders "not set", a missing `*_email` renders
  empty.
- **Structured variables & counts** — `{sources}` (comma list of the sources in scope),
  `{entitlements_table}` (HTML table "Entitlement | Source | Identity | Privileged" with a
  plain-text fallback, capped at 20 rows + "and N more"), and `{total_count}`, `{decided_count}`,
  `{completion_percent}`, plus `{open_campaign_count}` for digests. Rendering is medium-aware —
  the table is HTML in the HTML body and text in the text body, never HTML in plain text.
- **Scoped notification rules** — a rule overrides an event's subject/intro and adds extra
  recipients (role or explicit identity) for a matching scope, most-specific-wins
  (`privileged_only` > `access_profile` > `source` > `all`; lowest id breaks ties).
  `GET/POST /api/notifications/rules`, `PUT/DELETE .../{id}`.
- **Per-event digests** — a policy `digest` toggle collapses a repeating event into one mail per
  recipient per interval listing every open item (`{open_campaign_count}`), tracked by a
  `ReminderState` sentinel so repeats, escalation and `max_repeats` still apply.
- **Conditional frequency** — `repeat_while_pending_gt` (default 0) stops a repeating event once
  only that many items remain open (0 = today's behaviour).
- **Optional email branding** — a singleton `email_branding` (signature, logo URL/alt, `#rrggbb`
  colour) applied to every outbound mail and degrading to the default look when empty; the logo
  is fetched by the mail client, never the server. `GET/PUT /api/notifications/branding`.
- **UI** — the Email settings modal gains an expanded placeholder catalogue with a live preview
  ("not set" for missing role names), digest + "repeat only while pending > N" fields per policy
  row, a Notification rules tab with an editor, and a Branding tab with a live preview.
  Screenshots `150-…` to `159-…`, captured by `scripts/phase_k_screenshots.py`.

### Lifecycle events & bounded automation rules (Phase L, v1.2.0)

- **Lifecycle events from sync diffs** — `joiner`, `mover`, `leaver`, `access_granted` and
  `access_removed` events are derived from the before/after state of a source sync (leavers reuse
  Phase I `LEAVER_STATES` + `precedence.lifecycle_from_status`). Derivation is a defensive
  sync-end hook that never fails the sync, idempotent via a unique `dedupe_key`, so re-syncing an
  unchanged source derives nothing new.
- **Bounded automation rules** — `automation_rules` react to lifecycle events from fixed enum
  lists only (no scripting, no expression language): conditions `always` / `source` /
  `department` / `account_type` / `privileged` / `lifecycle_state`, actions `notify` (Phase K
  template, default `lifecycle_event`, recipient roles `manager` / `source_owner` / `technician` /
  `reviewer` / `administrator` / `identity` with an admin fallback) / `task` (`remove` / `grant` /
  `review`, reusing Phase H) / `access_request` (reusing Phase H) / `mark` (lifecycle state or
  active flag, applied **and** announced via the notify path). `rule_for` is most-specific-wins
  (explicit condition > `always`; lowest id breaks ties) — exactly one winner per event.
- **Seeded defaults + clone** — a fresh database seeds three enabled templates (joiner/mover →
  `task(review)`, leaver → `task(remove)`, all `always`); `POST /api/automation/rules/{id}/clone`
  duplicates any rule into a new `enabled=false` draft with a `"(copy)"`-suffixed name to tune and
  dry-run without touching the template.
- **Fire-once engine on the scheduler** — a leased `automation_rules` job evaluates each
  unprocessed event once (`automation_runs` is UNIQUE on `event_id`); a failing action is audited
  without blocking the sweep, and `POST /api/automation/evaluate` runs it on demand.
- **Global events page + identity timeline** — `GET /api/lifecycle/events` (typed filter,
  `{items,total}`; admins/auditors see all, reviewers their own) and
  `GET /api/identities/{id}/timeline` (lifecycle events merged with audit entries).
- **Dry-run editor** — `POST /api/automation/rules/dry-run` and `/{id}/dry-run` preview what a
  rule would do against unprocessed events, sharing the exact matcher + action-description
  builder with the engine and writing nothing.
- **UI** — a Lifecycle events page (Identity sidebar group), an identity detail timeline, and an
  Automation section (rule list, enum-picker rule editor, live dry-run panel). Design system only,
  dark mode, keyboard, a11y, responsive 1024/1440. Screenshots `180-…` to `189-…`, captured by
  `scripts/phase_l_screenshots.py`.

### Time-bound access, approver delegation & bulk requests (Phase N)

- **Time-bound access** — a request carries an optional `starts_at` and/or `expires_at` window. A
  future `starts_at` still routes and collects approvals immediately, but lands in a new
  `scheduled` status (no grant task); the leased, single-owner `time_bound_access` scheduler job
  (or `POST /api/time-bound/run`) opens the grant task at `starts_at` and sends the
  `request_activated` mail. At `expires_at` it opens one `remove` remediation task per profile
  entitlement the recipient still holds, moves the request to a terminal `expired` status and
  sends the `request_expired` mail. Auto-grant/auto-revoke open tasks — they never write to a
  source. The deadline state is shown on cards, the drawer and the stats bar (Scheduled /
  Expiring 30 d).
- **Approver delegation** — an approver delegates their approval authority to another identity for
  a time window (e.g. vacation). Routing substitutes the delegate in place of the delegator and
  records `delegated_from_identity_id` on the approval row (auditable, "Grace acting for Frank").
  A new active delegation supersedes the current one; delegator or admin may cancel; validation
  forbids self-delegation, inactive delegates and past/backwards windows; an auditor is read-only.
  Delegation applies to approval routing only (submit, preview, reassign), not fulfilment or
  remediation.
- **Bulk & scheduled requests** — `POST /api/requests/bulk` submits many requests at once, each
  inside its own savepoint, returning per-item `{created, failed}` results (one bad item never
  rolls back the others). The request modal, bulk modal and `create_request` all accept the same
  Start/Expiry window, so bulk and scheduling compose.
- **UI** — Start/Expiry fields in the request and bulk modals, Scheduled/Expired badges and
  deadline lines on My requests and Access requests, a "For <delegator>" chip on delegated
  approval rows and the routing preview, a bulk-request entry point, and a Delegations section
  (list + editor + cancel). Design system only, dark mode, keyboard, a11y, responsive 1024/1440.
  Screenshots `191-…` to `199-…`, captured by `scripts/phase_n_screenshots.py`.

### UX, languages & scale (Phase U, v1.4.0)

- **Global search** — a top-bar search box over one grouped, RBAC-scoped endpoint
  (`GET /api/search?q=&limit=`) returning identities, accounts, entitlements, sources, access
  profiles, campaigns, catalog roles and requests; scope matches each list endpoint so search
  never leaks more than a list page. `Cmd/Ctrl+K` or `/` focuses it; the dropdown is
  keyboard-navigable with grouped headings.
- **Saved views** — per-user filter/column/sort snapshots on the core list pages, with rename,
  set-default and delete; a dropdown saves and applies the current list state.
- **Bulk actions** — checkbox selection and a bulk bar; v1 actions are identity enable/disable,
  access-request cancel and entitlement CSV export, each as one audited per-item `{done, failed}`
  result (never a source write-back).
- **Keyboard shortcuts** — always-on `Cmd/Ctrl+K` / `/` (search), `g d/i/s/c/a` (navigate), `?`
  (shortcuts overlay), toggled in Settings.
- **WCAG 2.1 AA** — axe-core in the gate over every route in light and dark at 360 and 1440:
  focus-visible indicators, form `htmlFor`, dialog focus traps, table `aria-sort`, a skip link and
  scrollable-region focus.
- **i18n** — `i18next` + `react-i18next` with UI strings in locale files (`en` default) and a
  per-user language switcher; `Intl` drives date/number formatting. Data stays English.
- **Time zones** — per-user IANA `users.timezone` and a `ui_settings` `default_timezone`; a shared
  `formatDateTime` renders every timestamp in the user's zone while the DB stores UTC.
- **100k scale** — server-side pagination on hot lists, indexes on hot paths, and a seed generator
  + load harness proving p95 under target (list < 200 ms, search < 300 ms, dashboard < 500 ms) on
  Postgres at 100k identities. Screenshots `200-…`, captured by `scripts/phase_u_screenshots.py`.

### Available in Phase P (v1.7.0)

- **Multi-stage certification campaigns** — order stages `manager → entitlement_owner →
  source_owner` at creation (validated, no duplicates, ≤ 5). Each item advances stage by stage;
  a revoke at any stage wins immediately through the existing revocation path, and a stage with
  no resolvable reviewer is skipped audited. The detail page renders a stage timeline, a "my
  stage queue" filter and a per-item stage trail; campaigns without stages behave exactly as
  before.
- **Who-has-this-access** — for an entitlement, access profile or business role, admins and
  auditors see every identity that holds the access and the channel that brings it (direct
  account, profile, role, birthright), embedded in each object's detail view and audited.
- **Evidence packages** — reviewers attach notes, screenshots and screen recordings to a
  campaign: MIME whitelist, per-file and total caps, sha-256 recorded in the audit entry (and
  audited again on every download). Bytes live on disk under `SIA_MEDIA_DIR`; only metadata is
  in the database.
- **Compliance sign-offs** — an admin or the campaign reviewer signs off with role, scope and
  attestation, pinning the sha-256 of a deterministic, reportlab-rendered summary PDF
  (`/api/campaigns/{id}/summary.pdf`) whose same data always yields the same bytes.

### Available in Phase M (v1.6.0)

- **Business roles** — a role bundles access profiles from any source with an owner and an
  active flag. Membership is an **attribute rule ∪ manual members**, evaluated on read:
  `all`/`any` conditions over identity attributes and first-class columns (`department`,
  `title`, `location`, `lifecycle_state`, `email`, `username`, `display_name`), plus manual
  adds/removes that the rule wins over.
- **Birthright** — with `birthright_enabled`, members automatically receive one request per
  bundled active + requestable profile they lack (and have no open request for). Non-privileged
  profiles auto-approve into an open grant task; privileged ones route through normal approvals
  with the role as justification. A bulk "Generate" action sweeps current members.
- **Role certification** — review a role's membership with keep/remove decisions. Create
  snapshots the current members into items; start → decide (remove needs a reason) → complete.
  Remove drops a manual membership and records rule-based decisions without source write-back.
- **Co-occurrence suggestions** — read-only analysis of access profiles frequently held by the
  same identities, shown as suggested bundles with a one-click "Create role" prefill.

### Available in Phase E (v0.5.0)

- **Certification campaigns** — create a campaign with a scope (sources, entitlement types or
  everything), a reviewer and a due date; the wizard shows a live estimate of review items. Generate
  one item per (identity, entitlement) pair the identity holds; regenerate only replaces *pending*
  items and never discards a decision. Start, review, auto-complete on the last decision, cancel
  and reopen; CSV report with decisions and comments. Every step is audited.
- **My Reviews** — a reviewer's landing page with a focused queue (identity, entitlement, source),
  approve or revoke with a mandatory reason, a "All caught up" state, and a pending-count bell in
  the top bar. Reviewers only see campaigns assigned to their linked identity; admins may decide
  anywhere.
- **Access-profile assignment** — profiles list their holder counts; a detail drawer shows the
  bundled entitlements and current holders, with an assign modal (identity search) and remove.
  Audited, manual assignment (no provisioning in v1).
- **Dashboard governance** — campaign health (active, pending, overdue, completion %), top access
  profiles by holders and an upcoming-due list join the existing KPI cards.
- **Audit & admin UX** — the audit log gets quick date ranges, action and entity filters, a chain
  verification banner and CSV export. Users & Roles shows role badges, last sign-in, must-change
  and a **linked identity** picker (a reviewer needs one to receive campaigns).
- **Polish** — live global search over identities and campaigns (300 ms debounce), modal focus
  trap with Esc and focus restore, skip-to-content link, reviewer-scoped navigation, empty/error
  states with retry throughout, and a light/dark audit of every screen.

### Roadmap

- **Shipped** — Phases A–N, U and the connector pack (SCIM, Google Workspace, HR feed,
  Workday/SuccessFactors presets) with delta aggregation (v1.5.0), Phase M (business roles,
  birthright, role certification) in v1.6.0 and Phase P (multi-stage campaigns, who-has-this-access,
  evidence, sign-offs) in v1.7.0. See [TASKS.md](TASKS.md).

## Quick start

### Docker (recommended)

```bash
git clone <repo-url> simplified-iam
cd simplified-iam
docker compose up -d --build
```

The defaults work for a local trial — copy `.env.example` to `.env` only to customize (see [Configuration](#configuration)).

Then try governance end to end:

```bash
./scripts/smoke.sh                                   # 39 checks incl. a full campaign lifecycle
python scripts/phase_e_screenshots.py http://localhost:8095  # UI walkthrough (needs Playwright)
```

Open **http://localhost:8095**. On first boot with `SIA_ENV=dev` and no
`SIA_BOOTSTRAP_ADMIN_PASSWORD`, the app creates `admin` / `admin` and asks you to change the
password at first login. For anything beyond a local trial set a strong `SIA_SECRET_KEY` and
`SIA_BOOTSTRAP_ADMIN_PASSWORD` (or leave the password empty and create the admin through the
setup screen).

**Development login without the forced reset.** Only the built-in `admin` / `admin` default is
flagged for change; a password you set explicitly is honoured as-is. For a local or demo stack
put `SIA_BOOTSTRAP_ADMIN_PASSWORD=admin` in `.env` (the demo overlays, e.g.
`compose.demo-api.yml`, already default it to `admin`). If the password was already rotated:

```bash
docker compose exec -e PYTHONPATH=/app app /app/.venv/bin/python -m app.reset_admin --password admin
```

### Postgres

SQLite is the zero-config default and is fine for a single-machine, small-team install. Use
Postgres when you expect more than one app process, concurrent writers, or want the operations
tooling (pooling, `pg_dump` backups) of a real database server:

```bash
docker compose --profile postgres -f docker-compose.yml -f compose.postgres-app.yml up -d --build
```

The overlay points `app` at the `db` service (`SIA_DATABASE_URL=postgresql+asyncpg://…`); the
Postgres data lives in the `sia-pg` volume and the port is **not** published to the host. Back up
with `pg_dump` via `./scripts/backup.sh`. Connection pooling is controlled by `SIA_POOL_SIZE` /
`SIA_POOL_MAX_OVERFLOW` (asyncpg), and `SIA_POOL_PRE_PING` (default on) replaces stale pooled
connections. SQLite under multiple processes sets `PRAGMA busy_timeout` so a second writer waits
for the file lock instead of failing. See [docs/admin-guide.md](docs/admin-guide.md) for the full
backup/restore/upgrade story.

### Production deployment

The recommended production topology is **Postgres + a dedicated scheduler worker + two API
replicas**, behind a reverse proxy that terminates HTTPS:

```bash
docker compose --profile postgres \
  -f docker-compose.yml -f compose.worker.yml -f compose.postgres-app.yml \
  up -d --build --scale app=2
```

`compose.worker.yml` runs the leased scheduler in a separate `worker` container and switches the
app's scheduler off; `--scale app=2` scales the API. Only the app's port (or the proxy's 80/443)
needs to be reachable — the Postgres and worker ports stay on the compose network. `deploy/Caddyfile`
is a ready reverse proxy (automatic HTTPS, `X-Forwarded-*` headers). In production set at least
`SIA_ENV=production`, `SIA_SECRET_KEY`, `SIA_TRUSTED_HOSTS` and `SIA_BOOTSTRAP_ADMIN_PASSWORD`
(the app refuses to start without them); the Settings → **Production readiness** card tells you
what is still unsafe.

```mermaid
flowchart LR
    Browser["Browser"] --> Caddy["Caddy reverse proxy<br/>automatic HTTPS (80/443)"]
    Caddy --> App["app :8095<br/>FastAPI + SPA · scale app=2"]
    App --> PG[("Postgres<br/>db")]
    Worker["worker<br/>python -m app.worker<br/>leased scheduler"] --> PG
    PG -- "leases / claims" --> App
    PG -- "leases / claims" --> Worker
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

Microsoft Entra ID is configured against your real tenant — register an app, create a source
under **Sources → New source → Microsoft Entra ID**, and enable sign-in under
**Settings → Single sign-on** (see `docs/admin-guide.md`). There is no bundled Entra test double.

With the demo Web API (optional; a 45-user REST source with limit-offset and cursor paging):

```bash
docker compose -f docker-compose.yml -f compose.demo-api.yml up -d --build
python3 scripts/live_webapi_smoke.py   # bearer + limit-offset, then a cursor-paged variant
```

With the mock SCIM server and the mock Google Workspace directory (optional; both compose-network
only, no host port):

```bash
docker compose --profile mock-scim -f docker-compose.yml -f compose.mock-scim.yml -f compose.mock-google.yml up -d --build
docker cp scripts/live_scim_smoke.py scripts/live_hr_feed_smoke.py scripts/live_google_smoke.py simplified-iam-app:/tmp/
docker compose -f docker-compose.yml -f compose.mock-scim.yml -f compose.mock-google.yml exec app \
  /app/.venv/bin/python /tmp/live_scim_smoke.py       # 74 checks: paging, groups, enterprise attrs, deletion guard
docker compose -f docker-compose.yml -f compose.mock-scim.yml -f compose.mock-google.yml exec app \
  /app/.venv/bin/python /tmp/live_hr_feed_smoke.py    # 53 checks: template, leavers, authoritative profile
docker compose -f docker-compose.yml -f compose.mock-scim.yml -f compose.mock-google.yml exec app \
  /app/.venv/bin/python /tmp/live_google_smoke.py     # 69 checks: signed assertion, roles, privilege, secrets
```

The SCIM mock (`deploy/mock-scim`) serves 64 users in 8 groups with bearer token `mock-scim-token`
at `http://mock-scim:8080`; the Google mock (`deploy/mock-google`) verifies the service-account
assertion with its own key pair at `http://mock-google:8080`. Both overlays set
`SIA_ALLOW_PRIVATE_URLS=true` because the addresses are private.

With the mock LDAP directory (optional; delta aggregation):

```bash
docker compose -f docker-compose.yml -f compose.mock-ldap.yml up -d --build
docker cp scripts/live_delta_smoke.py simplified-iam-app:/tmp/ && \
docker compose -f docker-compose.yml -f compose.mock-ldap.yml exec app \
  /app/.venv/bin/python /tmp/live_delta_smoke.py   # LDAP modifyTimestamp delta, deletion guard
```

The LDAP mock (`deploy/mock-ldap`) serves a fake LDAPv3 directory whose entries carry
`modifyTimestamp` (glauth does not populate that attribute), so the connector's generic LDAP
delta filter can be proven live; an HTTP admin API on port 8080 mutates entries between syncs.
It binds on `ldap://mock-ldap:389` on the compose network only.

With Mailpit (optional; local SMTP sink for the email features):

```bash
docker compose -f docker-compose.yml -f compose.mailpit.yml up -d --build
docker cp scripts/live_email_smoke.py simplified-iam-app:/tmp/live_email_smoke.py
docker compose -f docker-compose.yml -f compose.mailpit.yml exec app \
  /app/.venv/bin/python /tmp/live_email_smoke.py   # 32 checks; Mailpit UI on the compose network
```

Mailpit listens on `mailpit:1025` (SMTP) and `mailpit:8025` (UI/API) inside the compose network
only; no host port is published. The production image has no `scripts/`, hence the `docker cp`.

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
cd backend && uv run pytest                 # backend test suite
cd frontend && npm run build                 # tsc -b && vite build
./scripts/smoke.sh                           # end-to-end smoke against localhost:8095
python3 scripts/acceptance_evidence.py       # deletion guard, correlation, audit tamper proof
# with the mailpit overlay up, from inside the app container (hostname `mailpit`):
docker cp scripts/live_governance_smoke.py simplified-iam-app:/tmp/ && \
docker compose -f docker-compose.yml -f compose.mailpit.yml exec app \
  /app/.venv/bin/python /tmp/live_governance_smoke.py   # 101 checks: precedence, routing,
                                                      # independence, remediation, policies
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
| `SIA_ALLOW_PRIVATE_URLS` | `false` | Allow private/plain-HTTP targets for Entra authority/Graph, Web API base URLs and next links, SCIM base/token URLs and Google token/Directory URLs (SSRF guard). Demo only. |
| `SIA_LDAP_ALLOW_PLAINTEXT` | `false` | Allow `ldap://` without StartTLS when `SIA_ENV=production`. Demo only. |
| `SIA_PTA_AUTO_PROVISION` | `true` | Create the app user row on first directory (PTA) login. |
| `SIA_PTA_DEFAULT_ROLE` | `reviewer` | Role given to an auto-provisioned PTA user. |
| `SIA_ENTRA_OIDC_ENABLED` | _unset_ | Show **Sign in with Microsoft** and enable the OIDC flow. Unset = on when tenant, client id and secret are present; `false` turns SSO off without deleting credentials; `true` alone does not enable a half-configured flow. |
| `SIA_ENTRA_OIDC_TENANT_ID` | _unset_ | Entra tenant id or verified domain for single sign-on. |
| `SIA_ENTRA_OIDC_CLIENT_ID` | _unset_ | App-registration client id for single sign-on. |
| `SIA_ENTRA_OIDC_CLIENT_SECRET` | _unset_ | App-registration client secret (write-only). |
| `SIA_ENTRA_OIDC_AUTHORITY` | `https://login.microsoftonline.com/{tenant}/v2.0` | OIDC authority; override for a test double. |
| `SIA_APP_BASE_URL` | `http://localhost:8095` | External base URL used to build the OIDC redirect URI. |
| `SIA_ENTRA_OIDC_AUTO_PROVISION` | `true` | Create the app user row on first Microsoft sign-in. |
| `SIA_ENTRA_OIDC_DEFAULT_ROLE` | `reviewer` | Role given to an auto-provisioned OIDC user. |

The `SIA_ENTRA_OIDC_*` variables are the **bootstrap fallback**. Once an administrator saves the
single sign-on configuration in the admin UI (**Settings → Single sign-on**), the database row wins
and the environment is ignored. Pulling the image fresh, there is no row, so the operator
configures Entra sign-in through the UI and tests it against the real tenant before enabling it.

## Screenshots

Phase A screens live in [`docs/screenshots/`](docs/screenshots): login, dashboard (light and
dark), sources, every wizard step, source detail tabs, identities, identity detail, entitlements
and audit. Phase B adds the LDAP wizard (connection, StartTLS, accounts), the LDAP source card
and detail, the identity-profile auth editor and a directory (PTA) login: `20-…` to `30-…`.
Phase C adds the Microsoft sign-in button, the Entra wizard, the Entra source detail, the
`entra_oidc` identity-profile mode, the OIDC callback view and an SSO dashboard as `alice`:
`31-…` to `41-…`. Phase D adds the Web API wizard
(type card, connection, mapping with auto-map, live test preview) and the Web API source detail
tabs: `42-…` to `48-…`, captured by `scripts/webapi_screenshots.py`. Phase H adds the precedence
modal with its impact preview, the identity provenance card, the manager lock, source
owner/technician, the routing card, the reminder-policy and template tabs, the locked-item banner,
the reassign modal, the approvals tab, My tasks, the remediation page and the notification bell:
`80-…` to `91-…`, captured by `scripts/phase_h_screenshots.py`. Phase H run 2 adds the request
modal with its routing preview, My requests, the approvals card and reassign modal, the locked
override state, the admin Overrides tab, the Access requests page and drawer, the grant task
page, the profile route editor and the notification bell: `100-…` to `111-…`, captured by
`scripts/phase_h2_screenshots.py`.
Phase O adds the connector
pack — the wizard's type tiles with the HR quick-start, the SCIM connection and its test
steps, SCIM preview rows, the Google service-account form, the HR preset mapping with its
profile preview, the type-aware SCIM / Google source detail, the privileged badge and the
Web API preset picker: `170-…` to `179-…`, captured by `scripts/phase_o_screenshots.py`.
Phase J run 2 adds the production-readiness card, the scheduler card, the Settings security
section, the metrics exposition and the Postgres + worker topology diagram: `140-…` to `144-…`,
captured by `scripts/phase_j2_screenshots.py`. Phase N adds the request modal Start/Expiry fields,
the my-requests deadline badges, the drawer time-window, the delegations list and editor, the
delegated approval banner, the bulk-request modal and the Scheduled/Expired status chips:
`191-…` to `199-…`, captured by `scripts/phase_n_screenshots.py`.

| | |
|---|---|
| ![Login](docs/screenshots/01-login.png) | ![Dashboard](docs/screenshots/03-dashboard.png) |
| ![Wizard](docs/screenshots/08-wizard-step3-mapping.png) | ![Identities](docs/screenshots/15-identities.png) |
| ![LDAP wizard](docs/screenshots/21-ldap-wizard-connection.png) | ![PTA login](docs/screenshots/30-pta-login-jdoe-reviews.png) |
| ![Microsoft sign-in](docs/screenshots/31-login-microsoft-button.png) | ![Entra wizard](docs/screenshots/32-entra-wizard-connection.png) |
| ![SSO review queue](docs/screenshots/41-entra-sso-alice-reviews.png) | ![Entra source](docs/screenshots/36-entra-source-detail-overview.png) |
| ![Web API wizard](docs/screenshots/43-webapi-wizard-connection.png) | ![Web API test preview](docs/screenshots/45-webapi-wizard-preview.png) |
| ![SCIM connection](docs/screenshots/171-scim-connection.png) | ![Google connection](docs/screenshots/173-google-connection.png) |
| ![SCIM source detail](docs/screenshots/175-scim-detail-overview.png) | ![Privileged badge](docs/screenshots/176-scim-entitlements.png) |
| ![Production readiness](docs/screenshots/140-readiness-card.png) | ![Scheduler card](docs/screenshots/141-scheduler-card.png) |

## What is not included

Mirroring [SPEC §9](docs/SPEC.md), v1.0.0 does **not** include: provisioning / write-back to
source systems, SAML SSO, password management or MFA integrations, delta aggregation, a workflow
engine, custom policy rules, AI features, multi-tenancy, or a SCIM server. Access profiles and
remediation tasks are recorded and decided inside Simplified-IAM; nothing is written back to a
source.

## Status

Phase M complete: business roles (bundles of access profiles across sources with an owner and
attribute-rule ∪ manual membership), birthright requests (auto-approved for non-privileged
bundles, routed for privileged), role certification (keep/remove over a role's membership) and
co-occurrence suggestions (descriptive) — on top of v1.5.0 — the connector pack (SCIM 2.0,
Google Workspace, HR feed template, Workday/SuccessFactors presets) and delta aggregation for
Entra and LDAP — on top of
Phase N complete: time-bound access (auto-grant at `starts_at`, auto-revoke at `expires_at`),
approver delegation (substitution + supersede + cancel, audited and time-limited) and bulk &
scheduled requests — on top of
v1.2.0 — Phase L complete: lifecycle events derived from sync diffs (joiner/mover/leaver/
access-granted/access-removed), bounded automation rules with a fire-once engine on the
scheduler, a global events page + identity timeline, and a dry-run editor — on top of
v1.1.0 — Phase K complete: email templates & notification rules (role variables, structured
variables and counts, scoped notification rules with most-specific-wins, per-event digests,
conditional "repeat only while pending > N" frequency and optional email branding) on top of
v1.0.0 — Phase J run 2 complete: Postgres fully supported (test parity, migration walk,
`READ COMMITTED` + pooling, live smoke), more than one app process (migration lock, scheduler
worker, `--scale app=2`, multi-worker smoke), secrets encrypted at rest (AES-256-GCM, rotation),
backup / restore / upgrade (manifests, scripts, docs), a Prometheus `/metrics` endpoint, and
hardening with a production-readiness card, security headers, production-mode validations and a
`deploy/Caddyfile` — on top of v0.11.0 — Phase J run 1 complete: campaign templates and recurrence
(fixed or manager reviewers, due-date actions, idempotent runs), scheduled reports (six built-ins,
on-demand export, email links without attachments, retention), and one leased scheduler — on top of
v0.10.0 — Phase I complete: separation-of-duties policies (block/warn, violations with evidence,
preventive checks on requests and profile assignment) and identity risk signals (dormant,
privileged exposure, service-account and leaver access) — on top of v0.9.1 — Phase H run 2 polish
(the Users page lists the accounts, a dialog keeps the focus while a reason is typed, the dashboard
says when it cannot load) on top of v0.9.0 — Phase H run 2: access requests with parallel
approvals, the strict self-approval rule (locked rows + admin-approved overrides), reassignment,
grant tasks fulfilled by hand or detected by the next sync, and request notifications — on top of
Phase H run 1 (authoritative precedence, manager / source owner / technician mappings, routing
settings, reviewer independence, remediation tasks, notification policies), Phase G (email +
outbox), Phase E (certification campaigns), Phase C (Entra ID + SSO), Phase B (LDAP + PTA) and
Phase A (foundations). See [TASKS.md](TASKS.md) for the roadmap.

## License

MIT — see [LICENSE](LICENSE).
