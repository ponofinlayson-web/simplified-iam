# Changelog

All notable changes to Simplified-IAM are documented here. Format follows
[Keep a Changelog](https://keepachangelog.com/), dates are ISO, versions semver.

## [Unreleased]

### Verified export schemas staged for delimited file sources

- **Research record.** For every vendor in the role catalog (24 vendors), the shipped data now
  documents the vendor's own user access export exactly: how it is produced in the admin console
  (or the canonical API/CLI/SQL output when no file export exists), file format and delimiter,
  a per-column description, and per-vendor confidence with the documentation sources
  (`docs/research/vendor-access-export-schemas.md`; shipped data
  `backend/app/data/export_schemas/*.json`, validated on load).
- **Staged and admin-editable.** The verified schemas stage into `source_export_schemas` on
  first access (seeded by migration 0021 through the same loader the app uses). Administrators
  edit the staged copy — column descriptions, the **entitlement** flag (columns whose values
  load into Entitlements) and the **privileged** flag (implies entitlement) — through
  `GET/PUT /api/sources/export-schemas`, with `POST …/{code}/reset` back to the verified copy
  and `POST …/reload` to pick up data updates without touching tenant edits. Reads and writes
  are administrator-only and every write is audited (`source_export_schema.update/reset/reload`);
  a PUT must match the staged column names exactly, so a schema's shape is never silently
  reshaped.
- **Wizard integration.** The delimited-file mapping step starts from a staged schema: picking
  the vendor prefills the columns, mapping hints, entitlement columns and privileged columns,
  with the vendor's documentation linked. The entitlement/privileged chips show the verified
  column descriptions.
- **Downline semantics.** Entitlements loaded from a privileged column are flagged
  `is_privileged` at aggregation — raise-only, consistent with connectors and catalog links —
  so they flow into certifications (campaign items carry the flag) and the risk engine's
  privileged-exposure signal.
- **Admin surface.** Sources → **Verified export schemas**: the vendor table (format, column
  counts, confidence, edited state), the per-column editor (description, entitlement, privileged)
  and reset/reload. Documented in the delimited-file docs page and `docs/SPEC.md` (F2.9).

## [1.8.0] - 2027-01-02

### Phase Q — integrations: webhooks, API keys, syslog export, ITSM sync, ingestion connectors, config transfer, launch links

- **Outbound webhooks / event stream.** Subscriptions (`*`, `domain.*` or exact actions) on any
  audit event: when `append_audit` commits, matching enabled webhooks get a `webhook_events`
  outbox row **inside the same transaction**, so a rolled-back write never emits (the hook is the
  single additive edit to the audit chain; `verify_chain` stays green). The scheduler pump
  delivers with `X-SIA-Event-Id/Type` and an `X-SIA-Signature: sha256=…` HMAC header (secret
  stored encrypted), backs off 1/5/15/60/240 min and exhausts after 12 attempts; `GET /api/events`
  browses the stream, `GET /api/events/catalog` lists every emittable action, and
  `/api/webhooks` CRUD + test + per-webhook deliveries are admin-only. Audited
  `webhook.created/updated/deleted/tested`.
- **API keys for machine principals.** `POST /api/auth/api-keys` mints a `sia_…` key (returned
  once) backed by a real users row with an unusable password hash, so existing RBAC and audit
  apply unchanged; `Authorization: Bearer sia_…` and `X-API-Key` both authenticate (cookie first,
  additive fallback). sha-256 stored with a display prefix, optional expiry, revocation, and
  `last_used_at`. Audited `api_key.created/revoked`.
- **Audit export to syslog (RFC 5424).** A read-only cursor (`syslog.last_audit_id`) walks the
  immutable audit ids and ships `<PRI>1 … [sia@48596 hash="…" prev_hash="…"] action` lines over
  UDP or TCP (local facility, app name configurable; failure-shaped actions map to warning
  severity). The structured data carries the chain hashes so a SIEM can verify chain continuity
  off-box; a failed batch keeps the cursor and records the error for the next tick. Settings,
  test endpoint and scheduler job under `/api/audit/syslog/*`.
- **ServiceNow / Jira remediation-task sync.** Task transitions enqueue `create`/`close` rows in
  an `itsm_sync_queue` (same transaction as the decision — a rolled-back task never opens a
  ticket); the pump pushes through the ServiceNow Table API or Jira REST v2 (basic auth,
  SSRF-guarded base URL, optional TLS verification toggle) and writes `external_ref/url/status`
  back onto the task. Status pull is **visibility only** — nothing a remote system says decides a
  SIA task. Manual per-task `POST /api/remediation/tasks/{id}/external-sync`.
- **Audit-log ingestion connectors.** Entra sign-ins (client credentials + Graph `$filter`
  paging), AWS CloudTrail `LookupEvents` (SigV4) and Okta system log (SSWS + Link-header paging)
  normalize vendor events into `ingested_events`, deduped per connector + external id, with
  best-effort identity correlation by email/UPN and watermark cursors (a fresh connector starts
  at now minus a 15-minute lookback, never the vendor's whole history). Events browsable at
  `GET /api/integrations/ingestion/events`; pulls audited `ingestion.pulled`.
- **Configuration export / import.** `GET /api/config/export` (admin) emits a versioned envelope
  of sources (config/correlation/schema — **never secrets**), notification rules, routing
  defaults, automation rules, webhooks, syslog, ITSM, ingestion and launch links;
  `POST /api/config/import` runs `dry_run` (default) inside a savepoint and honours
  `overwrite=false` (create-missing by natural keys only), reporting per-section
  created/updated/skipped. Audited `config.exported/imported`.
- **Recorded launch links.** Named operational URLs with an audit trail: every
  `POST /api/launch-links/{id}/launch` records who, when and from which IP, increments the
  counter and returns the URL for a new tab. Admin writes, auditor reads.
- Scheduler gains `webhooks_pump`, `syslog_export`, `itsm_sync`, `ingestion_pull` (13 jobs
  total); migration `0022_q_integrations` adds the 11 integration tables plus nullable
  `external_*` columns on remediation tasks. SAML remains out of scope by design.

## [1.7.0] - 2027-01-01

### Phase P — multi-stage certifications, who-has-this-access, evidence, sign-offs

- **Multi-stage certification campaigns.** A campaign can now be created with ordered stages —
  `manager → entitlement_owner → source_owner` (`stages` on create; validated: known kinds, no
  duplicates, at most five). Each item advances stage by stage: the current stage's reviewer
  decides, an approve moves the item to the next stage, a revoke at any stage finalises the item
  immediately through the existing revocation path (no second machinery), and a stage with no
  resolvable reviewer is skipped audited (`stage_skipped: no_reviewer`). The item carries
  `current_stage`, the campaign carries `stages`, `stage_progress` and `stage_decisions`; the
  legacy single-stage payload shape is unchanged byte-for-byte when no stages are configured.
  The Review queue gains `GET /api/campaigns/{id}/items?stage=mine` and the detail page renders
  a stage timeline, a "my stage queue" filter and a per-item `S1:approved · S2:pending` trail.
- **Who-has-this-access** — `GET /api/who-has` plus per-object routes
  (`/api/entitlements/{id}/who-has`, `/api/access-profiles/{id}/who-has`,
  `/api/business-roles/{id}/who-has`) answer, for exactly one of `entitlement_id`,
  `access_profile_id` or `business_role_id` (else 422), every identity that holds the access and
  the channel that brings it (direct account, access profile, business role, birthright),
  including the source account. Read-only, admin and auditor only, audited `who_has.viewed`;
  a **Who has this access** panel is embedded in the entitlement, access-profile and business
  role detail views.
- **Evidence packages.** `GET/POST /api/campaigns/{id}/evidence` and
  `GET/DELETE /api/campaigns/{id}/evidence/{eid}` store reviewer notes, screenshots and screen
  recordings as metadata rows with the bytes on disk under `SIA_MEDIA_DIR` (no BLOBs). Uploads
  are whitelisted by MIME (png/jpeg/webp/mp4/webm/wav/mpeg — 415 otherwise) and capped per file
  and per campaign total (413, audited `evidence.quota_exceeded`); the computed sha-256 is
  written **into** the `evidence.uploaded` audit entry, and every download is audited with the
  hash so an auditor can trace who took a copy of what. Writers: admin, campaign reviewer, item
  assignee; delete: admin only. Campaign detail gains an **Evidence** tab with preview links and
  per-row checksums.
- **Compliance sign-offs with a signed deterministic PDF.** `POST /api/campaigns/{id}/signoffs`
  records an admin-or-campaign-reviewer sign-off (role, scope, attestation text, sha256), the
  list endpoint shows them alongside the audit trail, and `GET /api/campaigns/{id}/summary.pdf`
  renders the reportlab summary (deterministic, seeded IDs; same bytes for the same data) whose
  sha256 is pinned in each sign-off. The detail page gains a **Sign-offs** tab and a signed
  **Summary PDF** download on the Report tab.

## [1.6.0] - 2027-01-01

### Email mock (Mailpit) removed

- The Mailpit compose overlay (`compose.mailpit.yml`), the **Local development (Mailpit)**
  preset, and the Mailpit-based live email smokes (`live_email_smoke.py`,
  `live_email_rules_smoke.py`) are removed. Email is verified against real providers: the
  confirmed Microsoft 365 OAuth2 client-credentials walkthrough (Office 365 Exchange Online
  application permission `SMTP.SendAsApp`, `New-ServicePrincipal`, the per-mailbox SMTP
  override, and the app's mailbox permission) is documented in the admin guide and
  `docs/site/email/settings.mdx`.
- The SMTP transport stays unit-tested against an in-process SMTP server (aiosmtpd), so no
  product behavior changes with this removal.
- The remaining live smokes that assert notifications through Mailpit (governance, requests,
  lifecycle, automation, time-bound, policy) are marked with a `PENDING MOCK REMOVAL` note
  and will be converted to `dev_sink=outbox_only` assertions one at a time, as each feature's
  real email path is confirmed.

### Microsoft Entra single sign-on — DB-backed configuration

- **Entra sign-in is configured in the admin UI**, not only in environment variables. A new
  `auth_settings` singleton (migration `0019`) stores tenant id, client id, client secret
  (encrypted at rest, write-only through the API), authority, redirect URL, auto-provision and
  default role. **Settings → Single sign-on** now edits it, with a **Test connection** that
  performs a real round-trip (discovery → JWKS → token-endpoint credential probe). The
  `SIA_ENTRA_OIDC_*` variables remain as a bootstrap fallback only — the database row wins once
  saved. Endpoints: `GET/PUT /api/settings/auth`, `POST /api/settings/auth/test`.
- **UPN/email correlation** — SSO now matches the user and identity by both the token's UPN and
  email (case-insensitive), so a tenant whose UPN differs from the email still resolves the user
  created from the directory sync instead of auto-provisioning a duplicate.

### Settings + Entra single sign-on documentation, and the mock Entra tenant is removed

- **The Settings page and Entra single sign-on are documented in full** (`docs/site/admin/settings.mdx`,
  `docs/site/admin/security.mdx`, `docs/site/sources/entra-id.mdx`): every Settings card, the
  SSO fields, what **Test connection** proves (discovery → JWKS → token probe, with
  `invalid_grant` meaning credentials were accepted and `invalid_client` meaning a wrong secret),
  the redirect-URI registration steps (including `AADSTS500113`), UPN/email correlation and the
  auto-provision rules.
- **The mock Entra tenant is removed.** `deploy/mock-entra`, `compose.mock-entra.yml` and the
  `mock-entra` compose service are gone, along with `scripts/live_entra_smoke.py`,
  `scripts/entra_screenshots.py` and the Entra half of `scripts/live_delta_smoke.py` (now LDAP
  delta only). Entra ID is exercised against a real tenant; the other connector mocks (SCIM,
  Google Workspace, LDAP, Web API) remain.

### Business roles, birthright & role certification (Phase M, 1.6.0)

- **Business roles** — a named bundle of access profiles with an owner, an active flag and a
  birthright toggle. A role may bundle access profiles from **any** source (unlike a single
  access profile, which stays within one source). Membership is an **attribute-based rule ∪
  manual members**, re-evaluated on read so sync-driven attribute changes are always current.
  The rule supports `all`/`any` over conditions (`eq`, `ne`, `contains`, `starts_with`,
  `ends_with`, `in`, `exists`) resolved against identity attributes and the first-class columns
  (`department`, `title`, `location`, `lifecycle_state`, `email`, `username`, `display_name`).
  Admin CRUD under `/api/business-roles`.
- **Birthright requests** — when `birthright_enabled` is on, a member automatically gets one
  request per bundled **active + requestable** access profile they do not already hold and have
  no open request for. **Non-privileged** profiles are **auto-approved** (request created
  `approved` with an open grant task, no approval rows, audit
  `request.birthright_auto_approved`); **privileged** profiles route normally with the
  justification `"Birthright access from business role <name>"`. Triggered by
  `POST /api/business-roles/{id}/birthright/generate` (bulk, optional `identity_ids`) and on
  manual member add.
- **Role certification** — review a role's membership with keep/remove decisions. A new
  certification snapshots the role's current members into items; it round-trips
  create → start → decide (remove requires a comment) → complete. A **remove** drops a manual
  membership when present and records the decision for rule-based members (the rule stays
  authoritative) — no source write-back. Endpoints under `/api/role-certifications`.
- **Co-occurrence suggestions** — `GET /api/business-roles/suggestions` computes pairs of access
  profiles assigned to the same identities (shared-holder count ≥ 2) and returns ranked,
  descriptive suggested bundles with a "Create role" affordance. Read-only analysis, no mutation.
- **UI** — Business Roles and Role Certifications pages (admin/auditor) with a suggestions
  panel, rule editor, member management and a review queue.

### Added

- **Role catalog: Oracle cloud applications (first wave)** — four new vendors, shipped
  disabled-by-default like the Phase F2 set: **Oracle Integration Cloud (OIC)** (8 predefined
  service roles: Service Administrator, Service Developer, Service Monitor, Service Deployer,
  Service User, Service Invoker, Service Viewer, Service End User), **Oracle EPM Cloud** (4
  functional roles: Service Administrator, Power User, User, Viewer), **Oracle Cloud
  Infrastructure (OCI) IAM** (12 common administrator groups modelled as roles — our own
  grouping, since OCI IAM is policy-based — with each role's canonical policy in
  `attributes.policy`), and **Oracle Fusion Cloud Applications** (19 curated "most common"
  roles: the cross-product abstract roles, the common implementation and security roles, and
  the most common Financials, HCM and Procurement job roles, each linking to its module's
  Security Reference guide). Sourced from the RAGFlow `oracle-{oic,epm,oci,fusion}` datasets;
  the shipped catalog then totalled 293 roles.
- **Role catalog: ten enterprise SaaS vendors** — the catalog grows to twenty-four vendors with
  ten more commonly-used enterprise SaaS applications, shipped disabled-by-default like the F2
  and Oracle sets: **Salesforce** (standard profiles), **ServiceNow** (base system roles),
  **Snowflake** (system-defined roles), **MongoDB Atlas** (organization and project roles),
  **Confluent Cloud** (predefined RBAC roles), **Databricks** (admin roles and system groups),
  **Cloudflare** (account-level roles), **HubSpot** (user permissions), **Zoom** (account roles)
  and **Workday** (delivered security groups). Sourced from each vendor's official
  documentation; the shipped catalog now totals 379 roles.
- **Connector presets: ten vendor CSV presets** — ten new `delimited_file` presets for the
  role-catalog SaaS vendors, each a non-authoritative account source (config-only: a field
  mapping, no correlation rules and no identity profile, so a vendor export never creates
  identities): **Atlassian** (users CSV), **AWS IAM** (credential report), **Datadog**,
  **Microsoft Entra ID**, **GitHub** (org members), **GitLab**, **Google Workspace**, **Okta**,
  **Slack** (members) and **Zendesk**. Each pre-fills a vendor-default mapping (native id,
  name, email, department / title / location / manager where the export has them) and
  `is_active` / `active_values` where the vendor reports a status column; the preset list grows
  from three to thirteen. `connector_presets` now validates every preset against its own source
  type's config model (`CONFIG_MODELS`), and `delimited_file.map_record` cleans each column once
  per row and resolves mapped fields through a case-tolerant lookup dict.

### Fixed

- **Entra real-tenant onboarding** — the OAuth2 token / authorize and JWKS URLs were built by
  appending `/oauth2/v2.0/...` to the `/v2.0` authority, producing
  `.../{tenant}/v2.0/oauth2/v2.0/token`, which a real Microsoft Entra tenant 404s on (the mock
  mirrored the bug, so smokes passed). The endpoints live one segment shorter under the tenant
  base; `EntraConfig` and `entra_oidc` now derive them by dropping the `/v2.0` suffix, and the
  mock's routes moved to the real Microsoft paths. Also fixed: `GET /users/{id}/memberOf`
  returns directory roles alongside groups and `_fetch_directory_roles` returns them again, so
  each directory role was listed twice per account and the second `account_entitlements` insert
  hit `UNIQUE(account_id, entitlement_id)`. Deduped at the connector (`_assemble_snapshot`) and
  defensively at the aggregation boundary (`apply_snapshot`).

### Marketing site (www/)

- **Marketing site in `www/`** — Astro 5 + Tailwind CSS v4, `output: 'static'`, TypeScript
  strict, `site: 'https://simplified-iam.com'`, Cloudflare Pages-ready. Brand-matched to the
  docs: the same logo SVGs, `#4F46E5` primary, Inter (self-hosted with `@fontsource`, no Google
  Fonts). No analytics, no cookies, no third-party requests; the only JavaScript is an inline
  theme toggle, the mobile menu and the gallery filters.
- **Pages** — Home (hero + dashboard shot, four pillars, eight feature cards, the three-step
  loop, a 14-shot tour, security strip, roadmap teaser, SoftwareApplication JSON-LD), Features
  (8 features, Connect / Govern / Prove / Run, each with what / why / how and docs links),
  How it works (an inline-SVG governance loop, the quickstart commands, six steps with real
  screens), Screenshots (every docs screenshot with its caption - 120 once the connector pack's shots are in - filterable by area; the gallery's group ranges are checked against the captions file so a new shot cannot be dropped silently),
  Security (eight defaults, the audit chain, a deployment checklist, honest limits, private
  reporting), Roadmap (shipped / next / planned from TASKS.md, no dates, plus not-built),
  Get started (requirements, compose, production, from source), Changelog (generated from
  CHANGELOG.md), FAQ (12 questions, FAQPage JSON-LD), Community, Privacy, 404.
- **Generated content, checked in CI** — `www/scripts/sync-screenshots.mjs` copies
  `docs/screenshots/` and the captions file; `gen-changelog.mjs` turns `CHANGELOG.md` into
  `src/content/changelog.json` (`####` sub-headings of a phase block become
  "Phase - Added" sections, not raw bullets); `check-generated.mjs` fails on a missing or stale copy
  (`npm run check`, `npm run test`, and the new `www` CI job). `public/og.png` is rendered from
  `src/og/home.html` with Playwright. `scripts/check_www.py` crawls the site: every internal
  link 200, every image decoded, no horizontal overflow at 360 / 1440 in both themes.
- **Cloudflare** — `public/_headers` (HSTS + preload, nosniff, DENY framing, referrer and
  permissions policies, a self-only CSP with the inline styles/scripts the site uses, immutable
  cache on `/_astro/*`), `robots.txt`, sitemap, canonical URLs; `www/README.md` documents the
  Pages settings and how to add a page or a screenshot. Docs links point at the MDX files in
  the repository until `docs.iam-simplified.com` is live (`docsHref()` is the one place to
  change).
- **Accessibility and performance (Phase W verification)** — the `ink-muted` / `ink-faint`
  tokens clear WCAG AA 4.5:1 on every surface in both themes; `CodeBlock.astro` makes every
  code block keyboard-scrollable (`tabindex="0"`); the latin Inter subset is declared in
  `global.css` and preloaded from `Base.astro` (nine font files → two, hero no longer re-wraps
  on font swap). axe-core: 0 violations on all 12 pages × light/dark × 360/1440, including the
  open mobile menu and every gallery filter. Lighthouse 12: 100 / 100 / 100 / 100 on every
  page, desktop and mobile, CLS 0 (the 404 scores SEO 66 by design — it is `noindex`). Copy
  fixes traced to the repository: thirteen SMTP presets (`PRESETS`), v0.9.0 described as the
  tagged release (one module holds the version and the last tag), competitor names only in the
  FAQ.

### Documentation site (Mintlify) and continuous integration

- **Public documentation site under `docs/site/`** (Mintlify) — 64 pages: Introduction with
  role-based entry points (administrator, reviewer/approver, requester, auditor) and "I want to…"
  task cards, Concepts, Feature tour, Roadmap, Licence; Getting started (requirements, install,
  first boot, 10-minute quickstart, configuration, upgrade, backup); Sources and connectors
  (wizard, delimited file, LDAP / Active Directory, Microsoft Entra ID, Web API, test & sync,
  troubleshooting); Identities (correlation, authoritative profiles, accounts & entitlements);
  Governance (access model, campaigns, reviewing, completion & overrides, remediation, access
  requests); Role catalog (vendors & enablement, native roles, linking, refresh, access profiles);
  Email and notifications (SMTP settings, templates, policies, delivery log); Administration
  (users & roles, settings, audit log, scheduler, security, troubleshooting); Reference; and a
  Contributing guide. One page per role. Every UI page follows one template (purpose →
  prerequisites → Steps with the real UI labels → screenshot in a `Frame` → pitfalls → related)
  and all 106 feature screenshots are captioned and reachable from the screenshot index.
- **Generated reference — no hand-typed tables that drift.** `scripts/gen_docs_reference.py`
  emits `reference/env-vars.mdx` (every `Settings` field cross-checked with `.env.example`),
  `reference/screenshots.mdx` (every file in `docs/screenshots/` with its caption),
  `reference/rbac.mdx` (every API operation with the roles its dependencies require) and
  `openapi.json` (the REST API tab). It fails when a setting has no description or a screenshot
  has no caption. `backend/tests/test_docs_reference.py` regenerates into a temp dir and asserts
  the committed files are identical, so a later phase that adds a setting fails CI until the docs
  are regenerated.
- **`scripts/check_docs_site.py`** crawls the running site: every navigation page 200 and not the
  not-found shell, every image loaded (`naturalWidth > 0`), the internal engineering documents
  404, and a full-page screenshot of every page (dark mode for the landing pages) written outside
  the repository. Exit non-zero on anything broken.
- **`.github/workflows/ci.yml`** — `backend` (uv sync, pytest, ruff check, ruff format --check),
  `frontend` (npm ci, `npm run build`) and `docs` (regeneration check + test) on push to `main`
  and on pull requests. README gains a Documentation section and the CI badge.
- **Internal documents never publish**: `docs/briefs/`, `docs/research/`, `docs/adr/`,
  `docs/SPEC.md`, `docs/decisions.md`, `AGENTS.md` and `TASKS.md` live outside the site's content
  root and are listed in `docs/site/.mintignore`.

## [1.5.0] - 2026-12-30

### Phase O - connector pack (run 1)

#### Added

- **SCIM 2.0 sources** (`source_type = scim`, RFC 7644, read-only). `GET {base}/Users` with
  `startIndex` / `count` paging (stops on a short page or when the start index passes
  `totalResults`; an empty directory is 0 accounts, not an error), an optional `user_filter`,
  and `GET {base}/Groups` as the group catalog. Account attributes: `id`, `userName`,
  `name.formatted` / `displayName`, the work email (`emails[type eq "work"]`, then the primary,
  then any address — never an invented one), `active`, `externalId`, the enterprise extension
  (`department`, `manager.value`, `employeeNumber`, `division`) and `meta.created` /
  `meta.lastModified`. Membership comes from each user's `groups[]` (default) or, with
  `group_membership = group_members`, from each group's `members[]`. Groups become
  `{entitlement_prefix}{displayName}` entitlements (default prefix `scim:group:`). **SCIM groups
  are never privileged by rule**: privilege is the admin-only override or a catalog link, and a
  sync never lowers it. Auth reuses the Web API connector's machinery: `bearer`, `basic` or
  `oauth2_client_credentials` (token cached, refreshed once on a 401). The one secret is
  write-only (`connector_secret`, never echoed). Every URL passes the SSRF guard.
- **Google Workspace sources** (`source_type = google_workspace`, read-only). A service-account
  key file (`service_account_json`, write-only, up to 64 KB) is signed into an RS256 JWT
  assertion (`iss` = client email, `scope` = the three fixed `admin.directory.*.readonly`
  scopes, `aud` = token endpoint, `sub` = `subject_email` — domain-wide delegation) and exchanged
  for a cached access token refreshed before expiry and once on a 401. Directory API reads:
  `users` (`nextPageToken` paging, `projection=full`), `groups` + each group's `members`,
  `roles` + `roleAssignments` (optional, `fetch_roles`). Account attributes: `id`,
  `primaryEmail`, `name.fullName`, `aliases`, `suspended`, `archived`, `orgUnitPath`,
  `lastLoginTime`, `isAdmin`, `isDelegatedAdmin`, `creationTime`, `lastModifiedTime` and
  flattened `customSchemas.*` fields. Entitlements: `google:group:<email>` and
  `google:role:<name>`. **Privileged** = `isAdmin` or `isDelegatedAdmin` or an assigned role in
  the privileged list (the built-in super-admin role by id or `isSuperAdminRole`); the list
  extends through the existing privileged override, never by changing the catalog. Suspended
  users are kept and flagged inactive by default (`include_suspended`), archived users are
  skipped (`include_archived = false`).
- **HR feed template** — a `delimited_file` preset ("HR feed (standard template)") with the
  twelve standard columns (`employee_id, work_email, first_name, last_name, manager_email,
  department, job_title, location, country, employment_status, hire_date, termination_date`),
  a pre-filled mapping (display name composed from the name parts, manager = `manager_email`,
  `native_id` = `employee_id`), correlation on work email then employee id, and an
  **authoritative identity profile** whose `lifecycle_state` mapping reads
  `employment_status`: `active`, `leave` / `on_leave` / `parental leave`, `sabbatical`,
  `secondment` and `probation` keep the identity active; anything else (`terminated`, `fired`,
  `retired`, `inactive`, …) marks the identity inactive — a leaver. The file mapping's
  `is_active` / `active_values` fields disable a leaver's **account** on the same sync (never
  delete it). `docs/samples/hr-feed.csv` ships twelve rows (nine active, one on leave, two
  terminated). The wizard applies the template with one click and creates the profile with the
  source. `FileMapping` gains `first_name` / `last_name`, `is_active`, `active_values`.
- **Web API presets** — `backend/app/data/connector_presets/workday_raas.json` (custom report
  as JSON, Basic auth, `page` / `limit` paging in 1-based pages) and `sap_success_factors.json`
  (OData v2 `User` entity, rows under `d.results`, paging through `d.__next`), served by the new
  admin-only `GET /api/sources/presets` (`{items: [{code, label, source_type, vendor,
  description, notes, config, …}], total}`) and applied by the wizard's Web API tile. A new
  `odata_next_link` paging mode follows `d.__next` (OData v2) or `@odata.nextLink` / `__next`
  from the same page; the cursor mode cannot express a next link nested inside the payload, so
  the new mode was warranted (decisions.md). Both presets validate into a `WebApiConfig` at
  load time and in tests; **there is no live tenant** — they are validated against recorded
  shapes only.
- **`http_common.py`** — the Web API and Entra connectors' HTTP, paging, token-cache, redirect,
  size-cap, redaction and error helpers moved into one shared module as pure moves (their
  tests unchanged). `connector_secret` accepts up to 64 KB (a service-account key file).
- **Frontend** — wizard tiles for **SCIM 2.0** and **Google Workspace**, an **HR feed
  quick-start** on the delimited-file tile (pre-filled mapping, correlation and an authoritative
  identity-profile preview with department / title / location / manager / status), a
  **preset picker** on the Web API tile, `ScimConnection.tsx` and `GoogleConnection.tsx` in the
  `EntraConnection` style (write-only secrets, Test connection with step results, SCIM preview
  rows), and type-aware source detail cards (SCIM: groups, membership mode, pages, service
  card; Google: groups, admin roles, privileged / super / delegated admin counts).
- **Demo services and smokes** — `deploy/mock-scim` + `compose.mock-scim.yml` (profile
  `mock-scim`: 64 users / 8 groups over three pages at a 30-row cap, 4 inactive, 2 without a work
  address, bearer auth, `POST /admin/remove/{id}` for the deletion guard; `expose:` only, no host
  port), `deploy/mock-google` + `compose.mock-google.yml` (profile `mock-google`: 24 users,
  4 groups, 3 admin roles, 2 suspended, 1 archived, a token endpoint that **verifies the RS256
  assertion** and refuses a subject without delegation; `expose:` only).
  `scripts/live_scim_smoke.py` (74 checks), `scripts/live_hr_feed_smoke.py` (53 checks) and
  `scripts/live_google_smoke.py` (69 checks). Screenshots **170–179** via
  `scripts/phase_o_screenshots.py`.

#### Fixed

- Source detail's SCIM **Pages** stat read `stats.pages`, which the backend never writes
  (`pages_fetched`), so it showed "—" after a successful sync.
- Presets are listed only for administrators (`GET /api/sources/presets` → 403 otherwise);
  the router is registered before `/api/sources/{source_id}` so the path is not shadowed.
- **The connector pack ships its presets.** `backend/app/data/connector_presets/` is versioned
  data, but only the role catalog was excepted from the `backend/app/data/*` ignore rule, so the
  Workday RaaS and SAP SuccessFactors presets existed on the author's machine alone: every gate
  passed there, and a clean-checkout image answered `GET /api/sources/presets` with the HR
  template alone (the host verification's first run stopped `live_scim_smoke.py` at its first
  check). `.gitignore` excepts the directory, both files are tracked, and
  `test_shipped_presets_are_tracked_by_git` fails whenever a preset file is on disk but
  untracked (it was proven failing before the fix).
- **Source detail → Entitlements shows holders.** The tab's **Holders** column rendered a field
  that does not exist (`row.holders`) and was blank for every source while
  `GET /api/entitlements/{id}/holders` answered correctly; it renders `holder_count` as the
  Entitlements and Access profiles pages do. Found by the Phase O screenshot review (shot 176),
  proven on the host stack (eight holders on every SCIM group), shot recaptured.

#### Verification

- `uv run pytest` → 780 passed; `ruff check` / `ruff format --check` clean; `npm run build`
  green.
- `docker compose --profile mock-scim --profile mock-google … up -d --build` healthy;
  `scripts/smoke.sh` → `smoke.py`: 44 checks OK; `python3 scripts/smoke.py`: 44 checks OK;
  `live_scim_smoke.py` 74 checks; `live_hr_feed_smoke.py` 53 checks; `live_google_smoke.py`
  69 checks; `phase_o_screenshots.py` 170–179 (plus 171b / 173b / 178b variants) with per-shot
  MUST lists, geometry assertions and 0 page errors; `responsive_check.py` no horizontal
  overflow at 1024 / 1440; `GET /api/audit/verify` `{"ok": true, "first_bad_id": null}`;
  `admin/admin` logs in with `must_change_password=false`; `docker port` on both mock
  containers prints nothing.
- Host verification (goose, fresh volumes, every overlay incl. `mock-scim` / `mock-google` and
  the loopback-only Mailpit inspection overlay) at `83c4ccb`: 19 / 19 steps green — `smoke.py`
  44, Entra 30, governance 103, email 32, requests 153, SCIM 74, Google 69, HR feed 53, LDAP 18,
  Web API 25, catalog 48, audit verify `ok`, 0 × 5xx, `iag-*` untouched. Fast-forward merged to
  `main` and pushed.

### Phase O - connector pack (run 2)

Polish pass on the connector pack and its documentation-site pages. No migration, no API shape
change, no new dependency.

#### Fixed

- The wizard's **SCIM preview table** clipped its *Entitlements* column off the right edge of the
  `max-w-3xl` wizard and broke native ids mid-word (`user-` / `001`): a fixed layout with a
  `colgroup` now fits all six columns at 1440 and 1280 without horizontal scrolling — Email
  truncates with a title, *Active* is a compact badge, group names wrap onto further lines.
- The source detail's **Correlation → Uncorrelated accounts** card now says, when the count is
  above zero, *why* the accounts stay uncorrelated — whether the source is authoritative (creates
  identities) or only links to existing ones, how many rules it has and what each compares
  (`account attribute → identity attribute`), that the first match wins — and links the two
  fixes: **Edit the rules** (admin) and the **Uncorrelated** page. Data-driven from
  `Source.correlation_config` / `is_authoritative`; no API change.
- `scripts/phase_o_screenshots.py` framed shots 170 / 174 / 175 / 178b / 179 against the nearest
  inner scroller with a fixed 8 px offset, so a target landed flush under the 64 px top bar or
  was cut by the bottom edge: the helpers now scroll `main#main-content` with clear space under
  the bar, grow the viewport (≤ 1400 px) for a target taller than the frame, end a table frame on
  a row boundary, and assert that no line or control is cut by either frame edge; shot 172
  asserts the preview wrapper's `scrollWidth <= clientWidth` and every column in view at 1440
  and 1280. All 13 shots (170–179 incl. 171b / 173b / 178b) recaptured on the final build; captions
  of the frames whose content changed updated; `docs/site/images` and the `www` copies are the same
  files.

#### Documentation

- New *Sources and connectors* pages: **SCIM 2.0 source**, **Google Workspace source** and **HR
  feeds and presets** (the standard template, leavers, the Workday RaaS / SAP SuccessFactors
  presets), each with what the connector reads, how to obtain the credential, the wizard steps
  with shots 170–179, the presets' limits and a *Try it with the mock* section.
- The **Sources and connectors** landing page (and the concept card, the feature tour and the
  roadmap) list six connector types with cards for the new pages — no page says "four connector
  types" any more.
- **Generated `reference/connector-presets.mdx`**: `scripts/gen_docs_reference.py` renders every
  shipped preset from the loader behind `GET /api/sources/presets` (code, label, source type,
  vendor, URL pattern, auth, paging, record path, notes); `--check` fails on drift and
  `test_docs_reference.py` asserts every shipped preset file appears on the page.
- **Correlation** gained the section *Authoritative sources, correlation and the Uncorrelated
  tab*: who exists comes from an authoritative source's profile, which account is whose comes
  from the ordered rules or a manual link, what the tab explains and how to fix it; precedence
  governs attributes, not linking.
- *Test and sync* says what the source overview's **Pages** stat counts: the pages fetched from
  the connector (for SCIM, Users pages + Groups pages; for Google Workspace, every paged
  Directory list — users, groups, each group's members, the role list and role assignments; for
  a Web API source, every page of the record list), not table pages.

#### Polish pass 1 (host-review fixes)

- **Product copy** — the Correlation tab's *Uncorrelated accounts* explanation now states the
  two conditions exactly as the sync applies them: an authoritative source creates identities
  only when it has an **identity profile**, and the best-effort link (email → account name →
  native id) runs only on an authoritative source when its rules link nothing in that sync.
- **Pages corrected** — SCIM 2.0: the display name comes from the core `title`, the form's
  labels, the `filter` constraint and the wizard's pre-filled `email → email` rule; Google
  Workspace: the mock section says the wizard's **Test configuration** cannot reach the mock
  (the API smoke is the evidence) and what the service card shows; HR feeds: there is no server-side path, a sync reads the latest upload;
  Web API: five paging strategies with the `odata_next_link` row (`d.__next` / `@odata.nextLink`,
  stops on a missing, null or empty link); the Sources landing page and *Test and sync* say
  five / six; Correlation: both sides are stripped and lower-cased, the wizard pre-fills
  `email → email` for every type unless a preset sets its own rules, and a manual link is never re-matched (only accounts without
  an identity are tested). The generated screenshots page and the contributing page no longer
  claim every frame is 1440 × 900.
- **Screenshots** — captions now match their frames (170 shows the quick-start panel not yet
  applied, 178 / 178b are the step-1 preset picker, 177 names what the Google card shows);
  three new frames: **175b** (the Correlation tab's explanation), **178c** (step 2 with the
  preset's endpoint, auth, paging and page size) and **178d** (step 3 with `d.results` and the
  field map); shot 06 recaptured with six tiles. The walkthrough asserts that nothing starts at
  the bottom edge of the page column (a pixel check on the saved file), reveals lines cut by
  inner scrollers (the sidebar nav, a table's own box) at both edges, frames 171b / 175b / 178d
  to end where the next element begins, and ends 179 on a whole row.

#### Polish pass 2 (second host-review fixes)

- **Captions describe only what the frame shows.** 178 (step 1, picker closed on *Workday RaaS
  (Custom Report)*) no longer says the other vendors are "in its option list" — a closed native
  select shows one label; the caption now names the notes under it. 178c says the source is named
  *SAP SuccessFactors* and the header the frame shows (`Accept: application/json`); 42 (recaptured) describes the six tiles in order with Web API selected and the
  *Start from a preset* panel open; 171b quotes the Membership mode as the UI labels it ("user
  groups attribute"); the SCIM page's settings table matches that label.
- **False statements corrected** — *Test and sync*: the **Pages** stat for Google Workspace is
  every paged Directory list (users, groups, each group's members, the role list and role
  assignments), not "Directory API pages"; for a Web API source it is every page of the record
  list and of its entitlement catalog. *Correlation*: the wizard pre-fills `email → email` for every type **unless a preset sets
  its own rules** (the HR preset does). README: the Web API connector has **five** pagination
  strategies (the OData next link is the fifth), matching the schema and the docs pages.
- **Stale frame** — shot 42 was captured before the preset panel existed; recaptured with the
  tiles and the panel whole, and the walkthrough asserts the six tile labels, the panel title,
  its note and the footer.


### Phase O - connector pack (run 2 - delta aggregation)

Delta aggregation for the two directory connectors: a re-sync fetches only the records the
directory reports changed instead of a full snapshot. One migration (`0017_o2_delta`), no new
dependency, no version bump (the 1.5.0 version is assigned at merge time).

#### Added

- **Delta aggregation state** — a per-source `source_delta_states` row (kept out of the
  admin-owned `connector_config`) holding the Entra Graph `@odata.deltaLink` or the LDAP
  high-water `watermark` / DirSync `cookie`, written on every successful sync and cleared on a
  connector config/secret edit or the explicit reset.
- **Microsoft Entra delta** — `/users/delta` + `/groups/delta` with the stored `deltaLink`: the
  first run is a full snapshot and captures the link; later runs receive only changed/added/
  removed objects; `@removed` tombstones map to the deletion guard (account flagged inactive,
  never hard-deleted); `@odata.nextLink` is followed to exhaustion and an expired link /
  `resyncRequired` (410) falls back to a full read with a fresh link.
- **LDAP delta** — Active Directory's DirSync control (OID `1.2.840.113556.1.4.841`, cookie
  watermark) when the server advertises it, else a `modifyTimestamp` / `uSNChanged >= watermark`
  high-water filter over the existing ldap3 connection, plus a cheap id-only read whose diff
  feeds the deletion guard for removed entries. `delta_enabled` defaults on for Entra, off for
  LDAP.
- **Per-run delta stats** — `records_fetched`, `records_changed`, `delta` and `full` on the run
  stats and a run-log line (`Delta sync: fetched N changed record(s) …`) so a delta run is
  visibly smaller; the source detail and the Sync runs page show a Delta/Full **Mode** badge and
  a delta state card with a **Force full sync** action (`POST /api/sources/{id}/delta/reset`).
- **Mock + live smoke** — `deploy/mock-ldap` (a fake LDAPv3 directory whose entries carry
  `modifyTimestamp`) and `deploy/mock-entra` `/users/delta` + `/groups/delta` with a served-object
  counter and `resyncRequired`; `scripts/live_delta_smoke.py` (44 checks) proves full → mutate →
  delta (only the changed subset fetched) → removal → missing-account report → `resyncRequired`
  fallback for both connectors, plus audit and no-secret-echo.

#### Changed

- `sync_service` threads the stored delta state into the connector fetch and the new link /
  watermark back out; a true delta run rebuilds the full account list (stored accounts minus
  removals, overlaid with the changed subset) so `apply_snapshot`, correlation and the deletion
  guard are unchanged. The other connector types (delimited file, Web API, SCIM, Google) are
  untouched and green.

### Documentation site - polish pass 1

Review items on `docs/site` (twelve page items including the RBAC table paths), the walkthrough
punch list for shots 30 / 40 / 41 / 70–111 and the nits on the marketing site, then the host
review's fix round. No version bump, no migration, no API shape change, no new dependency.

#### Fixed

- Docs pages: the LDAP page's caption matches shot 30 (a reviewer lands on **My reviews**);
  the email delivery-log page shows the log page, not a drawer over it (new shot `76b` is the
  drawer, captioned as such); the templates page no longer promises a live preview the product
  does not have (the editor saves per event; a test email is sent from the Connection tab);
  the reset buttons are described correctly (templates tab restores the shipped templates, the
  policies tab resets the policies); the privileged-role frame is captioned as the badge plus
  the matched action; every frame sits under its own section (20, 31, 61, 74); landing and
  overview no longer repeat the same paragraph; the RBAC table's paths link to the pages that
  exist; generated reference tokens (env vars, paths, test names) break after `/` `_` `-`
  instead of mid-word, and a URL's `://` never breaks (A9). Shot 58's caption lists what the
  frame shows — the General, Authentication and Single sign-on cards and the top of the Email
  card — not the Aggregation and Instance cards below the fold.
- Shots 30 and 41: the top bar no longer CSS-capitalises user data (`Reviewer · J.doe`); an SSO
  identity created by a directory sync without a display name takes its name from the ID token
  at first sign-in (Alice Anderson instead of the UPN), never overwriting an existing name.
  A token name is clamped to the column length, an identity the user does not link is left
  alone, and a token without a name claim leaves the fields empty for the sync to supply (the
  login is never used as a display name).
- Shot 82: the Identities list shows whole addresses at 1440 — usernames and addresses break
  anywhere (`overflow-wrap: anywhere`) instead of being ellipsised; name and manager cells wrap
  and keep the full value on hover, and the authoritative-order line collapses to the
  first three feeds with the rest behind **more**. Shot 88 is now the review queue with the
  two locked rows (`88-campaign-locked-rows.png`; the banner shot is removed): `Self-review`
  on one line, **Reassign** and **Request override** where the decision buttons are.
- Shots 94 / 111: the bell badge equals what the panel lists, and the panel lists what needs
  attention. `NotificationBell` reads the pending reviews, the pending approvals and the inbox
  itself — unread only, one page of 200 (the API cap) — and sums the rows it renders, so a read
  notification leaves the list and the badge, and the Topbar's separate count can no longer
  race the panel; the panel is tall enough for the rows it has (`max-h-[min(60vh,40rem)]`)
  with a bottom fade only when the list actually scrolls. The walkthrough asserts
  `badge == 0 pending + 20 unread`.
- Overlays: `Modal` and `Drawer` are portalled to `<body>`. Rendered in place, a `space-y-*`
  page container gave the fixed `inset-0` box a `margin-top`, and the dim layer started below
  the top bar — the undimmed band with the cut brand text on every overlay shot. Every
  walkthrough now awaits the running animations and asserts the dim layer starts at the
  viewport top before a capture.
- Shot 80: the precedence modal's caption explains the two seeded feeds — the seeded order is
  `Shots second feed` above `Shots employees`, the draft moves it below, and the sample row
  `Shots second feed → Shots employees` names the source that supplies the attributes today
  and after the save. The walkthrough asserts every sample row reads `from → to`.
- Email settings: the tab strip is sticky at the top edge of the modal body (the Connection tab
  is taller than the body), so shots 71 / 73 / 74 show the tab in view with the body at its
  top and no band of scrolled fields above the strip.
- `www/`: the FAQ permalink is a labelled link that appears when the question is open, hovered
  or focused, and a URL that carries a question's hash opens that question (a malformed escape
  falls back to the raw hash); inline code chips break after `/` `_` `-` `,` `|` `{` `}` and
  the text inside a chip is literal (never emphasis or a link), and bold that wraps a chip
  (`**`granted`**`) renders as bold instead of literal asterisks; a changelog bullet that
  continues on the next line stays one item (the generated entries had unbalanced backticks);
  the Run-from-source table fits its card at 360 px with no mid-word break and no horizontal
  scroll; the home tour shows the delivery-log page and the access-profiles list instead of two
  drawer shots; no single-card feature row (Connect 3, Govern 3 + 3, Prove 2, Run 2 — a
  feature without a screenshot never spans).

#### Changed

- Shots 30, 40, 41, 50–66, 70–77, 80–94, 100–111 recaptured on the 0.9.1 UI from a sandbox
  stack (reviewer navigation without Dashboard, the manager line named, `<main>` scrolled to
  the top before every overlay, modal bodies at their top, taller viewports where the target
  needed one). New files `76b-email-message-drawer.png`, `51b-campaign-wizard-estimate.png`,
  `60c-catalog-admin-panel.png`, `65b-access-profiles-list.png` and
  `88-campaign-locked-rows.png`; `88-campaign-locked-banner.png` removed; no number
  renumbered. Every `docs/screenshots/*.png` copy in `docs/site/images/` and
  `www/src/assets/screenshots/` is byte-identical (125 compared). The screenshot index says
  what the frames are: 1440 px wide and 900 to 1800 px tall, a whole page, modal or drawer in
  view.
- The reassign dialog's reason is required (the hint says so); the Identities page's
  authoritative-order line collapses to three names; `docs/site/css/custom.css` (registered in
  `docs.json`) carries the inline-code wrap rule; `scripts/check_docs_site.py` accepts `--dark`
  and an output directory; `ldap_screenshots.py` / `entra_screenshots.py` /
  `live_entra_smoke.py` read `SIA_MOCK_ENTRA_CONTAINER` so they run against a worktree
  sandbox; `phase_e/f/g/h/h2` walkthroughs scroll the page scroller to the top before an
  overlay shot and assert the manager line, the sample rows and the bell badge.

#### Verification

- `uv run pytest` → 805 passed; `ruff check . ../scripts ../www/scripts` → All checks passed
  (207 files formatted); `gen_docs_reference.py --check` → OK: 4 generated files match;
  `npm run build` (frontend, `tsc -b && vite build`) green.
- `www`: `npm run check` → 0 errors, 125/125 screenshots byte-identical, captions
  byte-identical; `npm run test`, `npm run build` (12 pages), `npm run lint` green;
  `check_www.py` → 11 pages, broken images 0, overflowing (page, viewport, theme) combos 0.
- `mint validate` / `mint broken-links` (0) / `mint a11y` (64 MDX files with alt text, 0 issues)
  green; `check_docs_site.py` light and dark → `pages=64 images=361 broken=0`.
- Sandbox stack `simplified-iam-docs-polish` (app 8099, directory 13892 / 1638, mock Entra,
  Mailpit, own volumes): `admin/admin` logs in with `must_change_password=false`; `GET
  /api/audit/verify` → `{"ok": true, "checked": 1091, "first_bad_id": null}`;
  `live_ldap_smoke.py` 18 / 18 and `live_entra_smoke.py` 30 / 30 run from the host against it
  (`SIA_LDAP_HOST=ldap://localhost:13892`, `SIA_LDAPS_HOST=ldaps://localhost:1638`,
  `SIA_MOCK_ENTRA_CONTAINER=simplified-iam-docs-polish-mock-entra`); `ldap --only 30`,
  `entra --only 40,41`, `phase_e` (11 pages), `phase_f`, `phase_g` (9 shots), `phase_h`,
  `phase_h2` walkthroughs green on the final bundle with no console errors and no failed API
  calls. Every gate above ran against the sandbox; the host project's app (`simplified-iam-app`
  on 8095) was not touched.

## [1.4.0] - 2026-12-30

### UX, languages & scale pass

- **Global search** — `GET /api/search?q=&limit=` returns RBAC-scoped, grouped results across
  identities, accounts, entitlements, sources, access profiles, campaigns, catalog roles and
  requests; each item carries `type`/`label`/`href` the UI renders directly, and scope matches
  the corresponding list endpoint so search never leaks more than a list page. A top-bar search
  box (keyboard-navigable, grouped headings) is focused by `Cmd/Ctrl+K` and `/`.
- **Saved views** — a `saved_views` table + `/api/saved-views` router persist per-user
  filter/column/sort state on Identities, Accounts, Entitlements, Access Requests, Sync Runs and
  Audit; owner-scoped (admin reads all for support). A "Saved views" dropdown on each page saves,
  applies, renames, sets-default and deletes.
- **Bulk actions** — checkbox selection and a bulk bar on `DataTable`; v1 actions are identity
  enable/disable (`PATCH /api/identities/bulk-state`), access-request cancel
  (`POST /api/requests/bulk-cancel`) and entitlement CSV export. Each bulk write is one audit
  entry with a per-item `{done, failed}` result, never a source write-back.
- **Keyboard shortcuts** — a frontend-only `useShortcuts` hook + central registry with
  `Cmd/Ctrl+K` / `/` (search), `g d/i/s/c/a` (navigate) and `?` (shortcuts overlay); a Settings
  toggle persists "enabled" (default on). No command palette in v1.
- **WCAG 2.1 AA** — axe-core in the gate over every route in light and dark at 360 and 1440:
  focus-visible indicators, `htmlFor` on form labels, dialog focus traps + `role="dialog"` +
  `aria-labelledby`, table `aria-sort` semantics, a skip-to-content link and
  `scrollable-region-focusable` on overflow tables.
- **i18n** — `i18next` + `react-i18next` with every frontend UI string extracted to locale files
  (`en` default); a language switcher persists `language` per user and date/number formatting
  follows the locale via `Intl`. Seeded data, catalog descriptions, audit payloads and backend
  error strings stay English.
- **Time zones** — `users.timezone` (IANA) and a `ui_settings` singleton `default_timezone`
  (default `UTC`); the DB keeps storing UTC while a shared `formatDateTime` util renders every
  timestamp in the user's zone with the correct offset. A grouped, searchable timezone picker.
- **100k scale** — server-side pagination on the hot lists, indexes on hot paths, and a committed
  seed generator + load harness proving p95 latencies under target at 100k identities on Postgres.

## [1.3.0] - 2026-12-30

### Time-bound access, approver delegation & bulk requests

- **Time-bound access** — `access_requests` gains `starts_at` / `expires_at`; a future
  `starts_at` routes and collects approvals immediately but lands in a new `scheduled` status
  (no grant task), and the leased single-owner `time_bound_access` scheduler job (or
  `POST /api/time-bound/run`) opens the grant task at `starts_at` and sends `request_activated`.
  At `expires_at` it opens one `remove` remediation task per profile entitlement the recipient
  still holds, moves the request to a terminal `expired` status and sends `request_expired`.
  `scheduled` counts as open for the duplicate/cap rules; `expired` is terminal. Auto-grant /
  auto-revoke open tasks only — they never write to a source.
- **Approver delegation** — a new `approval_delegations` table and `delegations` router let an
  approver hand their approval authority to another identity for a time window. Routing
  substitutes the active delegate in place of the delegator and records
  `access_request_approvals.delegated_from_identity_id`; a new active delegation supersedes the
  current one, delegator/admin may cancel, and every write is audited
  (`delegation.create|cancel|superseded`). Delegation applies to approval routing only.
- **Bulk & scheduled requests** — `create_request` accepts `starts_at`/`expires_at`, and
  `POST /api/requests/bulk` submits many requests at once (each in its own savepoint) returning
  per-item `{created, failed}` results. `GET /api/requests/stats` gains `scheduled` and
  `expiring_30d`; the routing preview and approval rows expose the delegate.
- **UI** — Start/Expiry fields in the request and bulk modals, Scheduled/Expired badges and
  deadline lines, a "For <delegator>" chip on delegated approval rows and the routing preview, a
  bulk-request entry point, and a Delegations section (list + editor + cancel). Design system
  only, dark mode, keyboard, a11y, responsive 1024/1440.

## [1.2.0] - 2026-12-29

### Lifecycle events & bounded automation rules

- **Lifecycle events derived from sync diffs** — `joiner`, `mover`, `leaver`, `access_granted` and
  `access_removed` events are derived from the before/after state of a source sync (reusing Phase I
  `LEAVER_STATES` and `precedence.lifecycle_from_status` for leavers). Derivation is a defensive
  sync-end hook that never fails the sync, and is idempotent via a unique `dedupe_key`, so
  re-syncing an unchanged source derives nothing new.
- **Bounded automation rules** — `automation_rules` react to lifecycle events from fixed enum
  lists only (no scripting, no expression language): conditions `always` / `source` /
  `department` / `account_type` / `privileged` / `lifecycle_state`, actions `notify` (via the
  Phase K template, default `lifecycle_event`, with recipient roles `manager` / `source_owner` /
  `technician` / `reviewer` / `administrator` / `identity` and an admin fallback) / `task`
  (`remove` / `grant` / `review`, reusing Phase H remediation) / `access_request` (reusing Phase H)
  / `mark` (lifecycle state or active flag, which is applied **and then announced** via the notify
  path). `rule_for` is most-specific-wins — explicit condition beats `always`, equal specificity
  resolves to the lowest id — so exactly one rule wins per event.
- **Seeded defaults + clone** — a fresh database seeds three enabled templates (joiner → `task
  (review)`, mover → `task(review)`, leaver → `task(remove)`, all `always`); an operator can
  clone any rule (`POST /api/automation/rules/{id}/clone`) into a new `enabled=false` draft with a
  `"(copy)"`-suffixed name, then tune and dry-run it without touching the template.
- **Fire-once engine on the scheduler** — a new leased `automation_rules` job evaluates each
  unprocessed event once (an `automation_runs` row is UNIQUE on `event_id`); one failing action is
  audited as `automation.rule_failed` without blocking the sweep, and `POST /api/automation/evaluate`
  triggers the same sweep on demand.
- **Global events page + identity timeline** — `GET /api/lifecycle/events` (typed filter,
  `{items,total}`, RBAC: admins/auditors see all, reviewers see their own) and
  `GET /api/identities/{id}/timeline` (lifecycle events merged with audit entries).
- **Dry-run editor** — `POST /api/automation/rules/dry-run` and `/…/{id}/dry-run` preview what a
  rule would do against unprocessed events, sharing the exact matcher and action-description
  builder with the live engine and writing nothing.
- **UI** — a Lifecycle events page (Identity sidebar group), an identity detail timeline, and an
  Automation section with a rule list, a rule editor built from the enum pickers, and a live
  dry-run panel. Design system only, dark mode, keyboard, a11y and responsive 1024/1440.

## [1.1.0] - 2026-12-29

### Email templates & notification rules

- **Role variables** — templates can now address and name the people in an event: reviewer,
  manager, source owner, technician, requester, approver(s), decider and assignee (each with a
  `_name` / `_email` variant), resolved from the event's reference (campaign item, remediation
  task, override, access request). A missing `*_name` renders the literal "not set"; a missing
  `*_email` (and every other placeholder) renders empty.
- **Structured variables & counts** — `{sources}` (comma list of the sources in scope),
  `{entitlements_table}` (an HTML table "Entitlement | Source | Identity | Privileged" with a
  plain-text fallback, capped at 20 rows + "and N more"), and `{total_count}`, `{decided_count}`,
  `{completion_percent}` plus `{open_campaign_count}` for digests. Rendering is medium-aware: the
  table is HTML in the HTML body and a text list in the text body, never HTML in plain text.
- **Scoped notification rules** — `notification_rules` override a message's subject/intro and add
  extra recipients (role or explicit identity) for a matching event, most-specific-wins
  (`privileged_only` > `access_profile` > `source` > `all`; equal specificity resolves to the
  lowest id). `GET/POST /api/notifications/rules` and `PUT/DELETE .../{id}` with RBAC, validation
  and audit.
- **Per-event digests** — a policy-level `digest` toggle collapses a repeating event into one mail
  per recipient per interval listing every open item, with `{open_campaign_count}`. Tracked via a
  `ReminderState` sentinel (`reference_type="digest"`, `reference_id=0`), so occurrence, escalation
  and `max_repeats` still apply.
- **Conditional frequency** — `repeat_while_pending_gt` (default 0) stops a repeating event once
  only that many items remain open (0 = today's behaviour).
- **Optional email branding** — a singleton `email_branding` with signature, logo URL/alt and a
  `#rrggbb` brand colour, applied to every outbound mail and degrading to the default look when
  empty. `GET/PUT /api/notifications/branding`; the logo is fetched by the mail client, never the
  server (scheme validation, not SSRF).
- **UI** — the Email settings modal gains an expanded placeholder catalogue with a live preview
  ("not set" for missing role names), digest + "repeat only while pending > N" fields on each
  policy row, a new Notification rules tab with an editor, and a Branding tab with a live preview.

## [1.0.0] - 2026-12-29

### Production readiness (deployable for real)

- **Postgres, fully supported** — Postgres is the production database; SQLite stays the default
  for a single-machine small-team install. Migrations apply on an empty Postgres and upgrade from
  every earlier revision (a test walks `alembic downgrade`/`upgrade` one step at a time on both
  databases); the whole test suite runs against a throwaway Postgres database via
  `SIA_TEST_DATABASE_URL`. asyncpg runs in explicit `READ COMMITTED` isolation (the audit-chain
  CAS relies on it) with `pool_pre_ping` and configurable `SIA_POOL_SIZE` / `SIA_POOL_MAX_OVERFLOW`;
  SQLite gets `PRAGMA busy_timeout` for multi-process safety.
- **More than one app process** — a migration lock (`pg_advisory_lock` on Postgres, SQLite's file
  lock elsewhere) means two replicas booting at once do not both run Alembic (`SIA_RUN_MIGRATIONS`
  lets an operator leave migrations to the worker). `compose.worker.yml` adds a dedicated scheduler
  `worker` service and `--scale app=2` scales the API; the leased scheduler, the sync claim, the
  outbox claim and the unique `scheduled_for` keys make every row single-owner.
- **Secrets encrypted at rest** — AES-256-GCM via `cryptography` (no new dependency) with a
  12-byte nonce and AAD bound to `table:column`; `SIA_SECRET_KEY` is the key (or an
  install-generated `secret.key` outside production). `DataSource.connector_secret`,
  `email_settings.secret` and `oauth2_client_secret` are encrypted on write and decrypted on read;
  legacy plaintext rows decrypt as themselves and a startup sweep re-encrypts them. A wrong key
  raises a clear error naming the column and the fix; `python -m app.rotate_secret_key` rotates
  the key in one transaction.
- **Backup, restore, upgrade** — `python -m app.backup create` takes a consistent SQLite snapshot
  (`VACUUM INTO`) or prints the exact `pg_dump` command for Postgres; `scripts/backup.sh` wraps
  both into `backups/<ts>/` with a `manifest.json` and `sha256sums.txt`. `scripts/restore.sh`
  restores either database and verifies the audit chain afterwards. The admin guide documents
  backup/restore (the secret key is **not** in a backup) and forward-only upgrades.
- **Metrics** — `GET /metrics` (Prometheus text exposition, no client library) with bounded
  request counters/histograms by route template and status class, scrape-time gauges (identities,
  accounts, sync runs, outbox, review items, requests, violations, audit head, scheduler job age,
  build info, process memory/gc/uptime). `SIA_METRICS_ENABLED` (default on) and an optional
  `SIA_METRICS_TOKEN` bearer guard.
- **Hardening and readiness** — security headers on every response (a self-only CSP, `nosniff`,
  `Referrer-Policy`, `Permissions-Policy`, `DENY` framing, HSTS when secure); production mode
  (`SIA_ENV=production`) refuses to start without `SIA_SECRET_KEY`, `SIA_TRUSTED_HOSTS` and a real
  bootstrap password, enforces a 12-character local password minimum, and warns on
  `SIA_ALLOW_PRIVATE_URLS` / plaintext LDAP. `GET /api/settings/readiness` (admin) scores twelve
  production-readiness checks (`pass` / `warn` / `fail`) rendered on the Settings → Production
  readiness card; `deploy/Caddyfile` provides automatic-HTTPS reverse proxying.
- **Docs and release** — README feature matrix through Phase J run 2, "What is not included",
  Postgres and production-deployment guides, `docs/decisions.md` records the production choices,
  the release checklist adds `pip-audit` / `npm audit` and the two-database + multi-worker smokes,
  and the Dockerfile base images are pinned by digest.

### Upgrade notes

- **No migration is required** — 1.0.0 adds no schema change. Migrations remain forward-only:
  back up first (`scripts/backup.sh`), `docker compose pull && docker compose up -d`, and restore
  (`scripts/restore.sh`) is the rollback path.
- **`SIA_TRUSTED_HOSTS` is now mandatory in production.** A production boot without it refuses to
  start; set it to your public hostname(s) before upgrading.
- **Production local passwords must be at least 12 characters**, and the bootstrap admin password
  is held to the same minimum. An existing `admin`/`admin` still logs in on a **dev** stack, but
  production readiness flags it as `fail` until the password is changed.
- **Secrets are re-encrypted on first boot** after upgrade (audited as `secrets.reencrypt` with the
  count only). Set the same `SIA_SECRET_KEY` as before the upgrade, or run the rotation tool with
  `SIA_OLD_SECRET_KEY`.

## [0.11.0] - 2026-12-29

### Governance automation and scheduled reports

- **Campaign templates** — reusable certification campaigns with a fixed reviewer or "each
  manager reviews their own team", a due-in-days window, reminders, and a due-date action
  (`none` / `auto_approve` / `escalate`). Recurrence (`none` / weekly / monthly / quarterly /
  yearly) schedules the next run; a run is idempotent per scheduled time so a second tick never
  duplicates a campaign. Manager mode groups in-scope identities by manager and creates one
  campaign per manager (orphans go to the fallback reviewer's campaign); zero-item campaigns are
  not started.
- **Due-date actions** — in the notification scan, a campaign past its due date with
  `on_due = auto_approve` decides its pending items once with `decided_by = "system:auto-approve"`
  and an audit entry, then completes (the completion mail follows); `escalate` sends the overdue
  escalation to admins even when the global escalation toggle is off; `none` keeps today's
  behaviour. A per-campaign reminder override wins over the global setting.
- **Scheduled reports** — six built-in reports (`access_review_status`, `violations_open`,
  `risk_high`, `requests_30d`, `privileged_entitlements`, `sync_health_30d`), exportable on demand
  to a CSV under the data directory, or scheduled (`daily` / `weekly` / `monthly`) with a list of
  recipient users and extra email addresses. Mail carries the summary, the first ten rows and a
  download link — no attachments. Runs and files older than `report_retention_days` (default 90)
  are swept by the scheduler.
- **One scheduler** — a job registry (`sync_due`, `email_pump`, `notification_scan`,
  `templates_due`, `reports_due`, `cancel_stale_runs`, `report_retention`) where each job runs in
  its own session with its own error handling, and a per-job lease (compare-and-set on
  `scheduler_leases`) makes a second app process harmless. `GET /api/settings/scheduler` exposes
  the enabled state, tick interval and per-job health.
- **UI** — `/campaign-templates` (list, editor, run detail) and `/reports` (built-ins, schedules,
  run history with download) for admins and auditors, a Settings → Scheduler card, and a dashboard
  "Upcoming reviews" card.

## [0.10.0] - 2026-12-27

### Separation of duties and risk

- **Separation-of-duties policies** — `sod_policies` with two sides of members (entitlement,
  access profile, catalog role), `block`/`warn` enforcement, source scope, owner and a shipped
  set of inactive example policies (`starter-sod.json`, "Use example" in the UI). Matching uses
  effective access (entitlements through *active* accounts); an access-profile member matches on
  all of its entitlements, a catalog-role member on any linked entitlement.
- **Violations** — one row per (policy, identity) with parallel per-side evidence; idempotent
  evaluation (create → open, re-run changes nothing, access removed → resolved, reappears →
  reopened, acknowledged past `ack_until` → open again). Acknowledge (note + optional until) /
  reopen, CSV export, filters and counts.
- **Preventive checks** — request submission and manual access-profile assignment run the what-if
  check first: a `block` policy returns 409 with the conflict list, a `warn` policy persists
  `policy_flags` on the request and shows a banner to the requester and approvers.
  `POST /api/policies/check` powers the request modal's live preview (reviewers: own identity only).
- **Risk signals** — `dormant_account`, `privileged_exposure`, `service_account_privileged`,
  `service_account_dormant`, `leaver_with_access`, with a cached 0–100 score and level per
  identity. Activity is read from `Account.attributes` via a per-source `activity_attribute` /
  `activity_format` (auto: ISO 8601 / `YYYY-MM-DD` / Windows FILETIME / Unix seconds); Entra
  flattens `signInActivity.lastSignInDateTime`, Google uses `lastLoginTime`. Triggers: sync end,
  policy change, manual assignment, identity lifecycle/account-type update, settings save.
- **UI** — Policies / Violations / Risk pages, dashboard "Policy violations" and "High-risk
  identities" cards, the identity risk card with a service-account toggle, the identities risk
  column, and the request conflict preview + approver banner.

## [0.9.1] - 2026-12-26

Phase H run 2 — polish pass 1. Cosmetic only: no migration; the one payload addition is two
names in the precedence preview's sample.

### Fixed

- **The Users page lists the accounts.** `GET /api/users` returns a bare array (its shape since
  Phase A), but the client typed it as a page and the view read `items`, so **Admin → Users**
  showed "No users" on every instance. The client now types the call as the array it is and the
  view renders it directly (no API change). Found while capturing the page for the documentation
  site; verified live on the inspection stack (23 accounts listed).
- **Typing in a modal keeps the focus.** Every modal's focus handling re-ran on each render of
  its parent (callers pass `onClose` as an inline arrow), so the cleanup pulled the focus out of
  the field after the first keystroke and the deferred focus landed on the header's **Close**
  button: the **Revoke access** reason accepted one character and then lost focus (the same for
  *Request an override* and every other modal whose form state lives in the page). The effect
  now runs once per open and leaves a field React focused on mount where it is, so the reason
  field is focused as soon as the dialog opens. Found by the owner; proven on the inspection
  stack (three characters typed one by one stay in the field, focus never leaves).
- The notification bell shows whole lines (title and body wrap to two lines) and the
  override-decided inbox message names the profile and the request instead of the storage
  key `access_request_approval`.
- The locked approval card prints its justification once, reads "on behalf of Diego Report"
  with the requester's name, and its chips use sentence case like the status beside them.
- The request modal's profile chip shows the source name instead of `Source #11`.
- The request drawer shows the requester's display name (login as secondary text), like the
  "For" box; the top bar avatar also leads with the display name. An administrator sees the
  display name of whoever decided or reassigned an approval ("Approved by Grace Reviewer").
- **The dashboard says when it cannot load.** The view ignored the error of its one request
  and drew its skeleton until data arrived, so a refused or failed `GET /api/dashboard` was an
  endless skeleton. The documentation shots after a pass-through login and after a Microsoft
  single sign-in showed exactly that: a reviewer account, for which the endpoint answers 403
  by the SPEC roles table. The view now shows the error with **Try again**; the reviewer
  navigation no longer offers **Dashboard** (reviewers land on **My reviews**, where the
  router has sent them since Phase E); shots 30 and 41 are recaptured as
  `30-pta-login-jdoe-reviews` and `41-entra-sso-alice-reviews`.
- **The precedence impact preview names the new manager.** The sample line of the
  **Authoritative precedence** modal read the change from a key the API never sent, so every
  manager change printed as a dangling `manager →`. The preview sample now carries the names
  behind the ids (`before_name` / `after_name`, the only payload addition in this release) and
  the line reads "manager → Carol" — or "manager → none" when the new order clears the
  manager. Found by the review of the refreshed documentation shots (shot 80).

### Changed

- Grant and remediation task badges use the shared status labels (`Pending`, not `open`).
- The requests page KPI chips share one height with their values on one baseline.
- The access profile route editor labels the bare holder counts ("3 entitlements").
- Settings page is wider so the Routing card fills its row; chip remove / move buttons are
  larger with visible focus rings.
- Campaign details keep each route hop whole and wrap between hops; the Progress card is
  sized to its content.
- The campaign item row no longer repeats the name of the person under review as the
  assignee.
- The remediation task actions are stacked with an even gap.
- Identities: username and email never wrap mid-address (ellipsis, full value on hover); the
  manager lock icon has a hover title.
- The top bar avatar initials come from the display name.
- Walkthrough scripts (`phase_g`, `phase_h`, `phase_h2`) capture whole elements only, and
  `phase_h` opens the Overrides tab that 0.9.0 introduced.
- The walkthrough scripts type every dialog reason one key at a time (`press_sequentially`)
  and assert that the whole text landed, so a dialog that loses the focus after the first
  character fails the run instead of posing for a perfect screenshot. `scripts/
  live_modal_focus.py` proves the revoke-reason focus on a running stack; the LDAP and Entra
  screenshot modules take `--only` and `SIA_BROWSER_ARGS` (a browser inside a container maps
  `localhost` to the host so the single sign-on callback reaches the stack).

## [0.9.0] - 2026-12-26

Phase H run 2: access requests & approvals with grant tasks.

### Added

### Added (Phase H run 2 — access requests, approvals, grant tasks)

- **Access requests** — a user (or an admin, or a manager with `allow_on_behalf`) requests a
  **requestable** access profile for an identity; the service validates the recipient, the
  duplicate and cap rules (`409 already_has_access`, `409 duplicate_open_request`, `400
  too_many_open_requests`), the justification rule, and resolves the approval route from the
  profile (`approval_route`, null = the default route; `other` identity; privileged profiles
  never accept the empty route) with the **recipient and the requester excluded** from every
  role. Statuses: `pending_override | pending | approved | rejected | cancelled | fulfilled`.
  Migration `0010_access_requests.py`; model files `access_request.py`, `access_request_approval
  .py`, `access_request_comment.py`; `remediation_tasks.kind` gains `grant`.
- **Strict self-approval rule** — a role whose resolved person is the recipient or the requester
  is not skipped silently: the row is created `locked` ("self-approval: needs an override") and a
  `self_approval_overrides` row (`reference_type = access_request_approval`) is opened for the
  administrators; the request waits as `pending_override`. An **approved** override unlocks the
  row (the decision carries `override_id`); a **rejected** one skips it and falls back to an
  administrator row when `fallback_to_admins` is on, else the request is rejected. Nobody
  requests or decides an override for themselves (403).
- **Approvals in parallel** — every role's row is created up-front and decided independently
  (compare-and-set; a second decision 409; a non-approver 403; a rejection needs a comment, 400).
  Any rejection rejects the request (the open rows are skipped); when no row is left the request
  is `approved` and a **grant task** opens for the technician (or an administrator when no
  technician resolves, or when the technician is the recipient) with the entitlement checklist.
- **Reassignment** — `POST /api/requests/{id}/approvals/{approval_id}/reassign` to any role
  (`manager | source_owner | technician | other`) with a required reason; the recipient and the
  requester are never valid targets (400); the new assignee is notified; a locked row can be
  reassigned instead of overridden; audit `approval.reassign`.
- **Grant fulfilment** — the technician/administrator marks the task done with a note → the
  request is `fulfilled`; the **sync-end hook detects** the grant when the recipient holds every
  entitlement of the profile (a partial hold leaves the task open); an admin cancelling the task
  cancels the request. The recipient can never close their own grant task (403).
- **Cancel, comments, rules** — `POST /api/requests/{id}/cancel` by the recipient or requester
  while open, by an admin before fulfilled; open approvals are skipped, overrides closed and the
  task cancelled; `POST /api/requests/{id}/comments`; comment threads on the request.
- **Notifications** — first notices and repeats through Run 1's policies
  (`access_request_approval_pending`, `access_request_fulfilment_pending`), one-off outcome
  events (`request_approved|rejected|cancelled|fulfilled`) to the recipient, all with deep links;
  reminder states close on decision, fulfilment and cancel; dedupe keys per row.
- **API** — `GET /api/requests` (admin/auditor all, others own; filters + `q`),
  `/api/requests/stats`, `/api/requests/mine`, `/api/requests/approvals/pending`
  (+ `count_only`), `/api/requests/routing` preview, `POST /api/requests`, detail with
  approvals/overrides/comments/task/timeline, nested `decide` / `reassign` / `cancel` / `comments`,
  `GET /api/requests/export.csv`; participants and admin/auditor read, others 404; auditor
  read-only. `app/routers/requests.py` (≤ 400 lines) + `request_approvals.py`;
  services `app/services/requests/{routing,requests_service,fulfilment,notifications}.py`.
- **UI** — request-access modal with searchable profile picker and **routing preview**
  (opened from My Access, Access Profiles and the profile drawer); **My requests** list + detail
  with step bar, approvals history and fulfilment box; **Approvals** cards with Approve / Reject /
  Reassign and the locked "Request override" state; admin tabs All pending / **Overrides** /
  **Locked**; the **Access requests** admin page with KPI chips, filters, table and drawer; the
  grant task page ("What to grant" with a checklist); the access-profile form's **Approval
  route** chips with one-click presets and reminder override; the routing settings card's request
  defaults; dashboard KPIs; bell deep links. Screenshots 100–111
  (`scripts/phase_h2_screenshots.py`).
- **Reviewer scope (requester persona)** — the SPEC's reviewer role is "own reviews + own
  profile" and the primary requester, so `GET /api/identities` returns the reviewer's linked
  identity and their reports, `GET /api/identities/{id}/entitlements` their own identity only,
  and `GET /api/access-profiles` the active, requestable profiles (a hidden/inactive profile
  answers 403 on a single read). Admins and auditors are unchanged.
- **Overrides link to the request** — `OverrideOut.access_request_id` (resolved through the
  approval row) lets the admin Overrides table link to `/my-requests/{id}` instead of an opaque
  "Approval #199".
- `scripts/live_requests_smoke.py` — 153 live checks against the compose stack with the
  `mailpit` overlay (8 sections: seed, submit rules, routing rules, grant, reassign,
  self-approval + overrides, reminders with real one-minute waits, reject/cancel/audit/evidence),
  plus the brief's hand-over (Frank reassigns to Grace by name; she decides), the owner-less
  route falling back to an administrator row in both the preview and the request, and the
  sync-detected grant (`verification = granted`, timeline *verified by sync* → *fulfilled*).

### Fixed (Phase H run 2)

- A grant task closed by the **sync** was verified as `removed` — the revoke vocabulary — and
  the technician's task page showed an emerald "removed" badge on a grant. Grant tasks now
  verify as **`granted`** (revokes keep `removed` / `still_present`); the badge is emerald for
  either verified outcome.
- `PUT /api/sources/{id}` dropped an explicit `null` for `owner_identity_id` /
  `technician_identity_id`, so choosing **None** in Source → settings saved, toasted success and
  silently kept the previous person. An explicit `null` now clears the field (a payload that
  leaves it out still keeps the stored value); the route then falls through to the next role or
  the administrator fallback, as documented.
- The closed-campaign sweep re-queued the creator's `campaign_cancelled` / completion mail on
  **every 30 s scheduler tick** when the first attempt had been skipped (email disabled, recipient
  without an address, or the undeliverable bootstrap `admin@localhost`): a skipped outbox row was
  written without its dedupe key, so the sweep never recognised it. Every outbox row — the skipped
  ones included — now carries the dedupe key; a repeat of the same event returns
  `duplicate = true` and adds no row.

### Added (Phase F2 — role catalog: ten vendors, per-vendor enablement, custom roles)

- **Five more vendors in the shipped role catalog** — Atlassian cloud administration (6 roles),
  GitLab (8), Datadog (4), Zendesk Support (6) and AWS IAM job functions (11) join the Phase F
  five, 250 roles in all, each from the vendor's official documentation with fetch dates and
  licence notes in the data README. Zoom was replaced by AWS: its help center serves only a
  JavaScript shell, so its role list cannot be quoted without inventing it. The loader now
  discovers every `*.json` file, so adding a vendor is adding a file (`schema_version` stays 1).
- **Per-vendor enablement** — `CatalogVendor.enabled`, seeded from the file's
  `enabled_by_default` on first sight only (the five new vendors ship disabled) and never changed
  by a reload. Admins enable a vendor from **Available vendors** (confirmation with the role and
  privileged counts; the roles are imported and naming-pattern suggestions run for that vendor)
  and can disable any vendor again. A disabled vendor is excluded from every active surface —
  role lists and detail, suggestions, auto-link, link creation, link summaries, access-profile
  pickers, reviewer badges, the dashboard KPI and the CSV export — through one query predicate,
  so no re-sync is needed and nothing is deleted: links, overrides and custom roles return
  unchanged on re-enable. Privileged inheritance is computed at read time
  (`effective_privileged`): an entitlement whose privilege rested only on a dormant link keeps
  its stored flag and shows an amber **dormant** badge. `PATCH /api/catalog/vendors/{code}`
  (admin; 403 otherwise; idempotent) audits `catalog.vendor_enabled {vendor, roles, privileged,
  links_created}` and `catalog.vendor_disabled {vendor, roles, dormant_links}`. Non-admins see
  the state and a hint. Migration `0009_catalog_enablement.py`.
- **Custom roles** — admins define roles inside an enabled vendor with the native-role attributes
  (name; key generated from the name and editable, unique per vendor; description, summary,
  category, tier, default, source URL, key/value attributes) and the same explainable privileged
  flag: a privileged custom role requires a reason (422), `privileged_basis = "custom"`.
  `POST /api/catalog/vendors/{code}/roles`, `PUT` / `DELETE /api/catalog/roles/{id}` (custom
  only; shipped roles answer 403 `native_role_read_only`), 409 on a duplicate key or name.
  Custom roles carry `origin = "custom"`, a violet **Custom** badge, **Edit** and **Delete** (an
  in-app confirmation that shows the linked-entitlement count; links are removed, privileged
  flags kept). The loader never overwrites or retires a custom role. Audited as
  `catalog.custom_role_created / _updated / _deleted`. Every role payload and the CSV export
  carry `origin`.
- The role list and drawer label tiers **Tier 0 · owner / Tier 1 · admin / Tier 2 · member** over
  the unchanged stored vocabulary; vendor toggles and the custom-role delete use in-app modals.
- Host-review fixes: the enabled-vendor tile is three stacked rows again (name + docs icon, one-line
  stats, badge + actions) in a content-width grid, so "Datadog · Observability platform" never
  truncates at 1440 or 1280 px; tier badges, the "Linked by" header and list-row privileged pills
  no longer wrap. The list-row pill caps at 22rem (14rem below 1400 px, because a table cell's
  min-content is its pill's cap) and role names stay on one line, so every column — Linked
  included — is in view at both widths. `phase_f2_screenshots.py` asserts tile and table geometry.
- `scripts/live_catalog2_smoke.py` (64 live checks against a running instance) and
  `scripts/phase_f2_screenshots.py` (walkthrough, screenshots 160–165).

## [0.8.1] - 2026-12-25

Host-verification fixes for 0.8.0.

### Fixed

- **Identity attributes from multi-valued directory attributes** are one clean scalar. A profile
  column mapped from an LDAP attribute the connector stored as a list (`mail`, `department`,
  `title`, `manager`, …) used to land as the Python list repr (`"['jdoe@corp.example.com']"`)
  on the identity and in correlation keys. Values are normalised to the first non-empty string
  before any transform, `manager` is read from the stored attributes when the typed field is
  empty, and the LDAP connector passes `manager` through. On boot, identities that already hold
  a list repr are recomputed from their accounts once (values a recompute cannot reach are
  unwrapped to the first element; a value that merely contains `['` is left alone).
- **`{recipient_name}`** in notification templates is rendered per recipient (identity display
  name → username → email; user display name → username → email; `there` as a neutral fallback).
  Administrators on the fallback/escalation path were greeted with the assignee's name and the
  self-approval-override mail said "Hello ,". The **first occurrence** of an event (task opened,
  reassignment, sync-verified outcome) is rendered the same way — found on the host after the
  first 0.8.1 build, where only the reminders carried the name.
- **Notification policies are listed by their readable names.** Two seeded policies (removal
  detected by sync, access still present) had no label, so the policies tab showed their raw event
  keys (`remediation_detected`, `remediation_still_present`). Every event the app emits now has a
  label and a test keeps it that way.

## [0.8.0] - 2026-12-25

Phase H run 1 — Governance: authoritative precedence, routing of revokes to technicians, reviewer
independence, and notification policies with strong seeded defaults.

### Added

- **Authoritative precedence** (`Identities → Precedence`): an ordered list of the authoritative
  sources, edited by drag-and-drop with a live impact preview (`POST /api/identities/precedence/
  preview`); **Apply order** saves and recomputes every affected identity in one step. Strict
  top-wins: the top authoritative source that has the identity supplies *all* attributes. Every
  identity carries an `attribute_source` (provenance card on the detail page); a manager set by
  hand is **locked** until unlocked. Non-authoritative sources never take part in the order.
- **Managers, owners and technicians**: source **Owner** and **Technician** on each source's
  Settings, a **Default technician** and the ordered **Routing** per action in Settings (revoke
  `technician → source owner → administrator`, approvals, fulfilment) with `resolve_route` /
  preview; the manager stays in the Identities modal.
- **Reviewer independence**: a reviewer's own items are auto-reassigned to their manager at
  generation, or generated **locked** when there is no manager. Deciding a locked item is refused
  (403 `self_review_requires_override`) for the reviewer and for an administrator who is the
  reviewee. **Override requests** (`/api/overrides`) carry a reason and need the approval of a
  different administrator; an approved override unlocks the item and the decision records
  `override_id`. `allow_self_review` on a campaign (or globally in Routing) turns the rule off.
- **Reassignment** (`POST /api/reviews/reassign`): to the manager, the source's technician, the
  source owner or another identity, with a required reason, never to the person under review;
  notification + audit, history kept on the item, bulk supported.
- **Remediation tasks** (`/api/remediation`): every revoke opens a task for the revoke route's
  first resolvable role (recorded in `route_used`), with the reviewer's comment as evidence and
  an email with an action link. `done` by the technician (the identity itself is refused),
  `cancel` by an admin, `reassign` with a reason, `backfill` for older revokes, CSV export, list
  counts and dashboard KPIs. The next sync **verifies** without write-back: access gone →
  `detected` / `verification=removed`; still held → `verification=still_present`; the assignee
  is notified in both cases. **My tasks** lists a user's own tasks.
- **Notification policies** (`/api/notifications/policies`, templates, states): per event —
  enabled, repeat every N minutes / hours / days / weeks / months (calendar month arithmetic),
  max repeats, escalate after N, subject and intro template with placeholders, reset to defaults;
  seeded strong defaults; a per-campaign `reminder_policy` overrides the global row. The scheduler
  scans every 30 s, sends the next occurrence only after the interval, closes the schedule when
  the action is taken, and escalates to the administrators. **In-app bell** with unread count and
  mark-as-read for every recipient with a login.
- UI: precedence modal, provenance card, manager column + lock, source owner/technician, routing
  card, locked-item banner, override requests, **Approvals** tab, reassign modal, **My tasks**,
  **Remediation** page with task drawer, reminder-policy and template tabs, notification bell.
- `scripts/live_governance_smoke.py` — 101-check end-to-end smoke (with Mailpit) covering every
  acceptance item of the phase.
- Admin guide: authoritative precedence, independence / overrides / reassignment, remediation
  tasks, notification policies, managers / owners / technicians, and the **compliance mapping**
  (SOX ITGC, ISO 27001 A.9.2–9.4, SOC 2 CC6–CC7, NIST AC-2/5/6, PCI DSS 7.2).

### Fixed

- Sync verification outcomes are now notified (one-shot `remediation_detected` /
  `remediation_still_present`); previously the task state changed silently.
- A remediation task that falls back to **any administrator** now notifies every admin's inbox
  at once and tracks the reminder state immediately; previously the notice waited for the next
  scheduler scan (up to 30 s).
- Identities → manager picker requested 300 rows against the API's 200 cap and came up empty.
  The manager, reassign and remediation pickers rendered blank options because they read a
  `name` field that identities do not have (`display_name` is used, then username/email/#id).
- The reassign modal only opens once an item is targeted (`items` non-empty), instead of on
  every campaign visit.
- `GET /api/reviews/queue?campaign_id=` filtered the rows but not `total`, which reported every
  pending item of the reviewer while the page held a single campaign's.

### Verification

- `scripts/live_governance_smoke.py` (103 checks, inside the app container with the
  `mock-entra` + `mailpit` overlays): precedence flip and recompute, provenance, owner /
  technician / manager lock, routing round-trip, self-review 403 → override → second admin,
  reassignment, revoke → task → done / detected / still-present, a repeated reminder in
  Mailpit, audit chain.

## [0.7.0] - 2026-12-25

Phase G — Email: one settings modal that can handle any SMTP setup, a durable outbox, and
certification notifications delivered by mail (launched, reminders, overdue escalation,
completed, cancelled).

### Added
- **Email settings** (migration `0007`): `email_settings` singleton and `notification_settings`
  singleton. Connection security `none | starttls | ssl`, authentication `none | password |
  oauth2_client`, write-only secret and OAuth2 client secret (`has_secret` /
  `has_oauth2_client_secret` over the API, never values), `from`/`reply-to`/`envelope_from`,
  optional `tls_ca_pem`, `verify_tls` (default **true**), HELO hostname, timeout, extra headers
  and a development sink (`outbox_only` → the row is `skipped`, never fake-sent).
- **Environment mode**: with no DB row and `SIA_SMTP_HOST` set, the effective config comes from
  `SIA_SMTP_*` (`source = env`, read-only in the modal, *Test connection* and *Send test email*
  still work). Saving in the UI creates the DB row; the new admin-only
  `DELETE /api/email/settings` ("Reset to environment") removes it again.
- **12 provider presets + Custom** in `app/services/email/presets.py` (Microsoft 365, Gmail,
  Google Workspace relay, Amazon SES, SendGrid, Mailgun, Postmark, Brevo, Zoho, Yahoo/AOL,
  self-hosted relay, local Mailpit, plus a blank Custom entry) that **pre-fill only** — every
  field stays editable. Each carries the vendor note and a link to the vendor's current
  documentation.
- **Sender** (`app/services/email/sender.py`, stdlib `smtplib` + `email.message.EmailMessage`):
  blocking I/O off the event loop, per-operation timeout, an `SSLContext` built from
  `verify_tls` + `tls_ca_pem`, **fail-closed STARTTLS**, implicit TLS for `ssl`, `login()` for
  password auth and `AUTH XOAUTH2` with a client-credentials token (cached in-process until 60 s
  before expiry). Errors normalised to
  `dns | connect | tls | auth | refused | timeout | protocol | rejected`, each with one
  plain-language sentence and never a secret.
- **Outbox** `email_messages` with a compare-and-set claim (`UPDATE … WHERE status='pending'`) so
  two workers can never send the same row, exponential backoff `1, 5, 15, 60, 240` minutes then
  `failed` after 6 attempts, per-recipient results, a `dedupe_key` unique per
  (campaign, recipient, template, reminder day), skip reasons (`no_recipient_email`, `dev_sink`,
  …), a delivery log and resend.
- **API** (`/api/email`): `GET/PUT/DELETE settings`, `GET presets`, `POST test-connection`
  (per-step results), `POST test-message`, `GET messages?status=&template=&limit=`,
  `GET messages/{id}`, `POST messages/{id}/resend`, `POST pump`, `GET/PUT notification-settings`.
  Readers (auditor) may read settings (masked) and the log; every write is admin-only and audited
  (`email.settings_update`, `.settings_reset`, `.test`, `.test_connection`, `.resend`, `.pump`,
  `.notification_settings`).
- **Certification notifications by mail**: `campaign_launched` (one per reviewer with an email),
  `campaign_reminder` (N days before due, deduped), `campaign_overdue` (reviewer + optional admin
  escalation, once per campaign), `campaign_completed` / `campaign_cancelled` (to the creator).
  Templates render a shared layout with the app name and `app_base_url`, always with a plain-text
  alternative. Manual "Complete" with pending items notifies too.
- **Frontend**: the **Email** card on Settings (status pill, from address, preset, **Configure**,
  **Delivery log**), the **`EmailSettingsModal`** (preset picker with vendor notes and doc links,
  connection/auth fields, write-only secrets, OAuth2 fields, Advanced with TLS warning + CA + HELO
  + timeout + header rows + dev sink + *Reset to environment*, a **Notifications** tab, step-by-step
  connection test, test message with Message-ID and a link to the log), and the **Delivery log**
  view (`/email/log`: status/template filters, table, detail drawer with a sandboxed HTML preview,
  text and redacted context, **Resend**).
- **Compose** overlay `compose.mailpit.yml` (Mailpit, internal `1025`/`8025`, **no host port**) and
  `SIA_SMTP_*` passthrough in `docker-compose.yml` (empty by default).
- `scripts/live_email_smoke.py` — 31 live checks against a running stack + Mailpit.
- `scripts/phase_g_screenshots.py` — UI walkthrough, screenshots 70–77.
- `aiosmtpd` as a **dev** dependency for in-process SMTP integration tests.

### Changed
- Local/dev addresses such as `simplified-iam@localhost` and `ops@mailpit` are now accepted for
  `from_email` / `reply_to` / `envelope_from` (a domain without a dot, ASCII alphanumerics, `-`
  or `_` only). Every dotted domain still goes through pydantic's full `EmailStr` check, and
  malformed addresses still return 422.
- `GET /api/email/settings` serialised `timeout_seconds = None` in env mode, because SQLAlchemy
  column defaults are not applied to a transient (never-inserted) object. The env row now sets
  the defaults explicitly and a regression test pins the full payload key set for both modes.

### Fixed
- The email settings modal could never return to environment-managed configuration once a row
  was saved; the DB row always won. **Reset to environment** closes that one-way door.
- **`POST /api/campaigns/{id}/start` could 500** (`MissingGreenlet`) and silently discard the
  status transition when a launch-mail dedupe key already existed. `outbox.notify()` now probes
  for the key first and inserts inside a savepoint, so a collision returns "duplicate" instead of
  aborting the caller's transaction; the transition hook logs and continues when the notification
  fails. Dedupe keys are built from the campaign's `created_at` (its instance), not its numeric
  id, because SQLite reuses ids after a delete — a new campaign no longer inherits the
  suppression record of a deleted one.
- **The test message could be starved**: `POST /api/email/test-message` pumped the single
  oldest due row, so an older leftover pending row (e.g. the launch mail of a deleted campaign)
  was delivered instead and the operator's message was reported as failed. The endpoint now
  delivers its own row (`pump(only_id=...)`).
- `scripts/live_email_smoke.py` passed on a host where the start had in fact failed with a 500:
  it never checked the response, and counted outbox rows by `reference_id` alone. It now asserts
  the transition, counts only rows for its own campaign instance, matches the delivered mail on
  its own unique campaign name, and seeds a reviewable source when a sibling smoke has left
  identities with no entitlements (32 checks, was 16).
- The connection-security labels ("STARTTLS (upgrade after connect)", "SSL / TLS (implicit
  TLS)") were clipped by the select at the modal's column width. Labels are now short
  (**None (plain SMTP)** / **STARTTLS** / **SSL / TLS**) and the explanation moved to a hint
  under the field; `scripts/responsive_check.py` now measures every option against its select
  at 1024 and 1440 px.
- The delivery-log drawer's HTML preview was a fixed 288 px iframe, so the mail's button was
  cut off. It now sizes to its document (capped at 640 px) and needs `allow-same-origin` to do
  so — without `allow-scripts` the framed mail cannot run anything, and the preview is only
  ever our own escaped templates.
- Screenshots 70–77 did not show what they are named for: the Email card ran under the fold,
  the advanced section and the per-step test results sat below the modal's scroll area, and the
  "saved" toast covered the drawer. `scripts/phase_g_screenshots.py` now scrolls each subject
  into its scroller and asserts the geometry before every shot, waits for toasts to clear, and
  sends a fresh test message so the log's first page holds this run's mail.


## [0.6.0] - 2026-12-25

Phase F — SaaS role catalog and explainable privileged classification: shipped vendor role
definitions, a privileged flag that names its reason, entitlement ↔ catalog links, tenant
overrides and naming-pattern suggestions, surfaced wherever access is reviewed.

### Added
- **SaaS role catalog** (migration `0006`): `catalog_vendors`, `catalog_roles`,
  `catalog_role_overrides`, `entitlement_catalog_links` and `catalog_settings`. Shipped,
  versioned data under `backend/app/data/role_catalog/` — Microsoft Entra ID (142 roles with
  descriptions and per-role action lists), Google Workspace (16), Okta (14), GitHub (13),
  Slack (30); 215 roles in total, each with vendor description, category, tier, source link,
  reviewed date and licence note. An idempotent loader upserts by `(vendor_code, key)` and marks
  missing roles `retired_at` (never deletes a linked role). `scripts/build_entra_catalog.py`
  regenerates the Entra file from Microsoft's permissions-reference page.
- **Explainable privileged flag**: `privileged_basis` ∈ `sensitive_action | vendor_marked |
  curated | null` with `privileged_detail`. The Entra rule set
  (`sensitive-actions.json`, 32 include / 3 exclude globs over `microsoft.directory` actions)
  implements Microsoft's `isPrivileged` semantics and is visible in the UI and at
  `GET /api/catalog/rules`; eight curated roles carry a vendor-sentence rationale. Tenant
  overrides live in their own table and never edit shipped data.
- **Entra directory roles** are ingested as `role` entitlements with
  `catalog_key = microsoft-entra-id/<template id>` (active assignments only); the mock Entra
  tenant serves `transitiveMemberOf .../microsoft.graph.directoryRole`.
- **Catalog linking**: auto-link by `catalog_key` / exact name (with connector-type vendor
  preference), tenant **naming patterns** per connector type (first capture group = role name)
  whose matches are *pending suggestions* with no privilege effect until an admin accepts or
  dismisses them, and manual link/unlink. A link raises `is_privileged` (never lowers it) and
  fills an empty description from the vendor text. Runs after every successful sync.
- **API** (`/api/catalog`): `vendors`, `meta`, `rules`, `roles` (vendor / privileged / tier /
  category / retired filters, search), `roles/{id}`, `roles/{id}/entitlements`,
  `suggest?entitlement_id=`, `suggestions`, `links` (POST/DELETE), `links/{id}/accept`,
  `auto-link` (`dry_run`), `roles/{id}/override`, `settings` (GET/PUT), `reload`, `export.csv`.
  Every authenticated role may read; auditors read + export; writes are admin-only.
- **UI**: **Role Catalog** page (`/catalog`, Sidebar → Access) with vendor cards, search,
  privileged/tier/vendor filters, basis tooltips, the collapsible sensitive-action rule set, a
  role drawer (description, summary, actions table, source link, review date, linked
  entitlements, admin override with note) and an admin panel (settings, naming patterns,
  pending suggestions with preview/apply/accept/dismiss, reload diff, CSV export). The
  entitlement drawer shows a catalog card with link/unlink and ranked suggestions; the
  entitlements list gains a *Vendor role* column and filter. Certification items (queue, items
  tab, decision modal, My Reviews) show a `Privileged · <role>` badge with the description as
  tooltip; the item serializer adds `privileged`, `privileged_source` and a `catalog` summary.
  Access profiles show "Privileged via catalog"; the dashboard KPI reports "n via catalog" and
  a "Privileged by vendor" list.
- Audit on every write: `catalog.link` (manual links and accepted pattern suggestions, which
  also record `accepted_from: pattern`), `catalog.unlink` (also when a pending suggestion is
  dismissed), `catalog.override`, `catalog.settings`, `catalog.reload`, `catalog.apply`.
- `scripts/live_catalog_smoke.py` (48 live checks), Entra smoke extended to 30 checks
  (directory roles), regression smoke covers catalog RBAC, `scripts/phase_f_screenshots.py`
  (screenshots 60–66 with rendered-text assertions), responsive check covers `/catalog`.

### Fixed
- `useAsync` gained an `enabled` option; the catalog role drawer no longer requests
  `/api/catalog/roles/null` while closed (was a 422 in the console on every page).
- `Badge` forwards a `testId` so walkthrough scripts can target badges reliably.

## [0.5.0] - 2026-12-24

Phase E — Access governance: certification campaigns, access-profile assignment, a first-class
audit and admin experience, and a product-level polish pass. This closes the v1 arc:
connect → correlate → govern.

### Added
- **Certification campaigns**: `campaigns` + `campaign_items` tables (migration `0004`);
  scope `{source_ids?, all_sources, entitlement_types?}`, reviewer identity, due date;
  draft → active → completed / cancelled state machine with `start`, `complete`, `cancel`,
  `reopen`. Generation creates one item per held (identity, entitlement) pair, is idempotent and
  only replaces *pending* rows. Decisions (`approved` / `revoked`) carry a comment and
  `decided_at` / `decided_by`; `revoked` requires a non-empty comment (HTTP 400). A campaign
  auto-completes on its last decision.
- `GET /api/campaigns` (status / name filter), `POST /api/campaigns`, `GET/PUT/DELETE
  /api/campaigns/{id}`, `POST .../generate|start|complete|cancel|reopen|decide`,
  `GET .../items`, `GET .../export` (CSV), and `POST /api/campaigns/estimate` for the wizard's
  live item count.
- **Review queue** (`/api/reviews`): the signed-in reviewer's pending items across active
  campaigns with identity / entitlement / source context, plus a counts endpoint for badges.
  Reviewer authorization is `campaign.reviewer_identity_id == user.identity_id` or admin.
- **Access-profile assignment**: `POST /api/access-profiles/{id}/assign|unassign`, a holders
  view and holder counts in the listing; audited.
- `users.last_login_at` (migration `0005`, idempotent) and a **linked identity** on users so a
  reviewer can be assigned campaigns.
- **Frontend**: Campaigns list (status, progress, due, reviewer, scope) and create wizard with a
  live estimate; Campaign detail with Overview / Review queue / Items / Report tabs and admin
  lifecycle actions; **My Reviews** with inline approve / revoke-with-reason and an "All caught
  up" state; access-profile detail drawer with holders and an assign modal (identity search);
  audit log with date presets, action / entity filters and a chain-verify banner; Users & Roles
  with role badges, last sign-in and an identity picker; dashboard campaign-health card, top
  access profiles and upcoming-due list; live global search (identities + campaigns, 300 ms
  debounce); pending-reviews bell; reviewer-scoped sidebar; modal focus trap, skip-to-content.
- `scripts/phase_e_screenshots.py`: Playwright walkthrough of every page that fails on console
  errors or failed API calls and captures the Phase E screenshots.

### Fixed
- **Audit chain no longer forks under concurrent writers.** The Phase D host run showed two rows
  with the same `prev_hash`. `append_audit` now claims a one-row compare-and-swap head
  (`audit_chain_head`, migration `0003`, seeded from the existing tail) *before* inserting, inside
  the caller's transaction; a losing writer re-reads and recomputes (bounded). A rolled-back
  caller leaves head and chain untouched. Correct on SQLite and Postgres and with
  `--workers > 1`; a process-wide lock would not have been.

### Changed
- The users API accepts `identity_id` on create and update.
- Dashboard payload adds `campaign_health` and `upcoming_campaigns`; the campaign card and top
  access profiles are computed with grouped aggregates (no N+1).
- `ProgressBar` moved into the shared UI kit.

### Verified
- `uv run pytest`: 408 passed. `npm run build`: green. `./scripts/smoke.sh`: 35 checks OK
  including estimate → create → generate → start → decide → auto-complete → export.
- UI walkthrough (`scripts/phase_e_screenshots.py`): 11 pages, 0 console errors, 0 failed API
  calls (light + dark screenshots).
- Audit chain: the `asyncio.gather` reproduction test (`tests/test_audit_chain_concurrency.py`,
  25 writers) passes, and a live parallel run of `live_webapi_smoke.py` + `live_entra_smoke.py`
  left `GET /api/audit/verify` at `{"ok": true, "checked": 394, "first_bad_id": null}`.
- Live smokes: Web API 25 checks, Entra 22 checks, LDAP 18 checks — all passing on 0.5.0.


## [0.4.0] - 2026-12-24

Phase D — Generic Web API sources: any REST API with JSON responses as an identity source.

### Added

**Backend**
- Web API connector (`app/services/connectors/web_api.py`, source type `web_api`): a declarative
  config (`WebApiConfig`) covering `base_url`, auth (`none`, `basic`, `bearer`, `api_key`,
  `oauth2_client_credentials` with an in-process token cache and refresh on 401), static headers,
  `accounts.endpoint` / `method` / `request_body`, `record_path`, `field_map`, entitlements and
  pagination. No code is required to connect a new system.
- Auth per request: `oauth2_client_credentials` POSTs the token URL as
  `application/x-www-form-urlencoded` with `client_id`/`client_secret`/`scope` and caches the token
  until expiry; `api_key` sends the configured header; `basic` uses HTTPBasic; `bearer` sends
  `Authorization: Bearer`. Credentials live in `connector_secret`, never in the config JSON.
- Pagination, all four shapes: `none` (single request), `limit_offset` (limit/offset params with a
  records-or-1-based-pages offset unit, stopping on a short or empty page), `cursor`
  (`cursor_path` → `cursor_param`, stopping when the cursor is missing) and `next_link`
  (absolute or relative, with a repeated-link loop guard). Every strategy is bounded by
  `max_pages` (hard ceiling) so a misbehaving API cannot loop forever.
- Record extraction via JSONPath-lite `record_path` (dotted segments, numeric indexes, bracket
  syntax, optional leading `$`). A path that does not resolve to an array is a clear error rather
  than an empty sync. Records without a `native_id` are skipped and counted, never silently
  dropped.
- Entitlements from an account field (list or separator-delimited string, upserted with a
  configurable type) and an optional catalog `endpoint` that supplies display names and
  descriptions; membership always comes from the account field either way.
- `validate` and `preview` return readable error mappings (401 → authentication failed, 404 →
  endpoint not found, timeout, connection refused, JSON parse error) and never leak the credential.
  `POST /api/sources/web-api/preview` (cert-admin) works before the source exists.
- Demo API (`deploy/demo-api/`, compose profile `demo-api`, compose network only): `POST /oauth/token`,
  `GET /v1/users` with both limit-offset (`per_page`/`page`) and cursor (`paging=cursor`) paging
  over 45 users with a pipe-delimited `roles` field, bearer **or** `X-API-Key` auth enforced, and
  `GET /v1/roles` as the catalog. Overlay `compose.demo-api.yml` sets
  `SIA_ALLOW_PRIVATE_URLS=true` for the demo only.
- `scripts/live_webapi_smoke.py`: live smoke that creates a bearer + limit-offset source, checks
  the preview maps rows, syncs and aggregates all 45 accounts plus the role entitlements, then
  repeats with a cursor-paged variant. Non-zero on failure.

**Frontend**
- Web API source type in the wizard: connection step (base URL, auth type selector with dynamic
  per-type fields, static headers, accounts endpoint, method, pagination with conditional fields,
  timeout and max-pages guards), records & mapping step (`record_path`, field-map grid with an
  **Auto-map common fields** shortcut, entitlements mode with conditional fields), and a review
  step with a live **Test configuration** preview showing status, latency and mapped sample rows.
- `Webhook` icon and a distinct teal accent for the Web API card, so it reads differently from
  file, LDAP and Entra sources.
- Source detail: `WebApiConfigCard` summarising base URL, endpoint, record path, auth type,
  pagination, paging params, timeout, max pages and the field map, with the secret masked as
  write-only. The file-upload panel is hidden for Web API sources.

### Changed
- `backend/pyproject.toml`, `frontend/package.json` and the version fallback bumped to `0.4.0`;
  the existing version test asserts `/api/health`, `/api/settings` and both packages agree.

### Security
- The Web API base URL and **every followed next link** pass through the existing Phase C SSRF
  guard (`app/core/net.py`); no second guard was written. Redirects do not cross hosts unless the
  target passes the same check, which closes host-hopping through a `next_link`.
- Response bodies are refused when `Content-Length` exceeds the configured cap, every request
  carries a timeout, and redirects are followed manually with each target re-checked by the guard.

## [0.3.0] - 2026-12-24

Phase C — Microsoft Entra ID: Graph aggregation and OIDC single sign-on.

### Added

**Backend**
- Entra ID connector (`app/services/connectors/entra.py`, source type `entra`): OAuth2
  client-credentials token fetch against `{authority}/oauth2/v2.0/token` with an in-process token
  cache keyed by `(token_url, client_id)`, paged `GET /users` following `@odata.nextLink` with a
  configurable `$select`/`$top`, `GET /groups` with an optional `groupTypes` `$filter`, and
  app-role assignments via `GET /users/{id}/appRoleAssignments` plus one service-principal read
  per resource to resolve role names. Memberships are read from whichever side needs fewer
  requests (`/groups/{id}/members` vs `/users/{id}/memberOf`). Graph `429` is retried once,
  honouring `Retry-After`; `401`/`403`/`404` map to actionable messages and never include the
  access token. Disabled Entra accounts land inactive; app roles with the same name on different
  resources are qualified (`Resource: Admin`).
- `EntraConfig` (`app/schemas/source.py`): tenant/client ids validated, `authority` overridable
  (`{tenant}` expanded), `graph_base` overridable, `page_size` 1–999, `group_types` and
  `user_select` (must contain `id`) validated.
- OIDC single sign-on (`app/services/entra_oidc.py` + `app/routers/entra_auth.py`):
  authorization-code flow with PKCE S256, signed httpOnly `state` cookie compared in constant
  time and single-use, JWKS-verified ID token (signature via PyJWT + cryptography, `kid`
  resolution, issuer, audience, expiry, nonce), claim-based identity mapping with auto-provision
  and inactive-user rejection. Endpoints: `GET /api/auth/entra/login`, `GET /api/auth/entra/callback`,
  `GET /api/auth/providers` (now reports `entra`), and `GET /api/health` reports the package version.
- Settings for SSO (`SIA_ENTRA_OIDC_*`, `SIA_APP_BASE_URL`) with auto-provision defaults mirroring
  the Phase B PTA ones. Unset `SIA_ENTRA_OIDC_ENABLED` means "on when tenant, client id and
  secret are present" so an empty `.env` can never half-enable the flow; `false` is a kill switch
  that turns SSO off without deleting the credentials, and `true` alone still requires them.
- Identity profiles: `auth_mode` accepts `entra_oidc` alongside `local` and `ldap`.
- `MappedRecord` carries first/last name and per-entitlement type overrides so the Entra connector
  can emit groups and app roles as distinct entitlement types.
- Mock Entra tenant (`deploy/mock-entra/`): FastAPI service on the compose `mock-entra` service
  only (no host port) serving the v2.0 token endpoint (client-credentials and authorization-code
  grants with PKCE verification), discovery, a startup-generated JWKS, Graph `users`/`groups`/
  `members`/`memberOf`/`appRoleAssignments`/`servicePrincipals`, and a stub consent page that
  auto-approves `alice@contoso.example`. Compose overlay `compose.mock-entra.yml` supplies the
  SSO env vars, so the default stack keeps single sign-on off.
- `scripts/live_entra_smoke.py`: 22-check live smoke (token fetch, Graph aggregation of users +
  groups + app roles, disabled-account handling, authorize URL, PKCE/state/nonce presence, httpOnly
  state cookie, full redirect-following OIDC login, session cookie, `/api/auth/me`, write-only
  secret, audit entry).

**Frontend**
- Entra wizard step (tenant, client id, secret, graph/authority overrides, paging and group/app-role
  options) and Entra source card/detail.
- **Sign in with Microsoft** button on the login page, shown only when the providers endpoint
  reports Entra enabled; no trademarked assets, a drawn mark plus text.
- `/auth/entra/callback` view ("Finishing sign-in…") that exchanges nothing itself — it reads the
  already-set session cookie, refreshes the user and toasts success or a readable error.

### Changed
- `APP_VERSION` now derives from installed package metadata (`app/core/version.py`) with a
  `pyproject.toml` fallback; `backend/pyproject.toml` and `frontend/package.json` bumped to
  `0.3.0` and a test asserts `/api/health` reports the package version.
- `GET /api/auth/providers` includes `entra`, so the login page no longer needs to probe.

### Security
- SSRF guard (`app/core/net.py`) for every user-supplied outbound URL: the Entra authority and
  Graph base, the OIDC discovery document and the provider-published `jwks_uri` are checked before
  any request is sent, so the client secret is never transmitted to a refused target. `https` is
  required (plain `http` only with `SIA_ALLOW_PRIVATE_URLS=true`), loopback / RFC 1918 / link-local
  (incl. the `169.254.169.254` metadata endpoint) / CGNAT / IPv4-mapped IPv6 are refused, a host
  with any non-public record is refused, and an unresolvable host is an error rather than a
  silent pass. 21 dedicated tests; unit tests stub the resolver so nothing touches the network.
- Client secrets remain write-only: absent from `SourceOut`, from audit details and from logs; the
  live smoke asserts the secret appears nowhere in the audit payload.
- ID-token negative paths are pinned by tests: wrong issuer, wrong audience, expired, not yet
  valid, bad nonce, tampered signature, unknown `kid`, unsupported algorithm — each rejected with a
  distinct error code.
- Callback never renders tokens into HTML; failures redirect with a machine-readable code only.

### Docs
- `docs/admin-guide.md`: "Connect Microsoft Entra ID" (app registration, application permissions
  with admin consent, client secret) and "Enable Microsoft sign-in" (redirect URI, env vars, claim
  mapping, auto-provisioning), plus the mock-tenant demo.
- `docs/decisions.md`: Phase C rationale (authority shape, membership strategy, app-role naming,
  state/nonce handling, mock networking, version derivation).
- README: Entra sync + Microsoft SSO in features, quick start with `compose.mock-entra.yml`,
  configuration table rows, Phase C screenshots.

## [0.2.0] - 2026-12-24

Phase B — LDAP v3 / Active Directory: directory sync and pass-through authentication.

### Added

**Backend**
- LDAP connector (`app/services/connectors/ldap_directory.py`, source type `ldap`): service-account
  bind, paged search with a hard page cap, configurable scope/filter/page size, `account_attr`
  with fallbacks (`sAMAccountName` → `uid` → `userPrincipalName` → `mail`), `memberOf` → CN
  entitlement names, optional group search for the group catalog, bind account excluded, entries
  without an account attribute skipped and counted. Blocking `ldap3` calls run via
  `asyncio.to_thread`; no DB transaction is held while the directory is read.
- Transport security shared by sync and PTA (`open_connection`): LDAPS (`ldaps://` or `use_tls`),
  StartTLS (`open → start_tls → bind`, fail closed — never falls back to plaintext), optional
  `tls_ca_pem` (inline PEM or path) and `tls_verify` (default **true**, warning carried in validate
  and audit details when off). `start_tls` + `ldaps://`/`use_tls` is a schema validation error.
- Plaintext guard: `ldap://` without StartTLS is rejected when `SIA_ENV=production` unless
  `SIA_LDAP_ALLOW_PLAINTEXT=true`.
- Bind password required whenever a bind DN is set — no anonymous/unauthenticated simple bind.
- Pass-through authentication (`app/services/pta.py`): resolve the user DN with the service
  account (LDAP-filter-escaped username), exactly-one-match rule, then bind as the user on a
  fresh connection. Generic 401 on any failure; `pta_login_success` / `pta_login_failed` audit
  entries with no password material. Identity-level lockout applies.
- Identity profile: `auth_mode` (`local` / `ldap`), `auth_source_id`, `pta_username_attr`
  (defaults to the source `account_attr`). Auto-provisions the app user row on first PTA login
  (`SIA_PTA_AUTO_PROVISION`, default true; role from `SIA_PTA_DEFAULT_ROLE`, default `reviewer`).
  The bootstrap admin always authenticates locally.
- `POST /api/sources/validate-config` (validate before save, secret accepted write-only) and
  `GET /api/auth/options` (drives the login hint and the profile editor).

**Frontend**
- Source wizard: LDAP / Active Directory type. Connection step with encryption select
  (None / StartTLS / LDAPS), host/port, service DN + required bind password, base DN, scope,
  filter, CA certificate (PEM) textarea/file picker and a verify toggle with an inline warning;
  accounts & entitlements step; review shows the derived config and the encryption badge; test
  runs validate with the secret; save starts the first sync.
- Sources list and source detail: encryption badge (Plain warning / StartTLS / LDAPS lock),
  directory connection card, accounts with identity-link badges, entitlements with holder counts.
- Identity profile editor: auth mode (Local / Directory), LDAP auth source, username attribute
  override; create and edit.
- Login: "use your directory password" hint when a profile uses PTA.

**Demo directory & tooling**
- Optional compose profile `directory` (glauth) on host ports `13890:389` / `1636:636`, service
  account `svc-iam`, six users in `engineering` / `admins`, LDAPS with a committed self-signed demo
  certificate; `deploy/glauth/directory-ca.pem` is the CA bundle.
- `scripts/live_ldap_smoke.py` / `.sh`: plain LDAP sync, LDAPS sync through the demo CA with
  `tls_verify=true`, and a PTA login as `jdoe`; every assertion printed, non-zero exit on failure.
- `scripts/ldap_screenshots.py`: captures the Phase B screens (`20-…` to `30-…`).
- 63 new backend tests (LDAP connector, StartTLS ordering and fail-closed, plaintext guard, bind
  password, PTA including the bootstrap-admin escape hatch, validate-config, auth options).

### Changed
- README: LDAP/PTA moved from roadmap to features; new settings documented; demo directory quick
  start. `.env.example` gains `SIA_LDAP_ALLOW_PLAINTEXT`, `SIA_PTA_AUTO_PROVISION`,
  `SIA_PTA_DEFAULT_ROLE`.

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
