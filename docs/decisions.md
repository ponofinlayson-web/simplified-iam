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
- **Phase B ports**: the glauth directory maps host `13890 → 389` (not `1389`, which is taken by
  another project on the shared host) and is reachable in-network as `ldap://directory:389`;
  LDAPS is on `1636 → 636`.
- **LDAP sync and PTA share one connect helper (`ldap_directory.open_connection`).** Both paths
  must open/start_tls/bind in the same order; a second implementation would drift and reintroduce
  a plaintext fallback or an unchecked bind.
- **Connections open with `lazy=False`.** A lazy ldap3 connection defers the bind to the first
  operation, so the service bind is never checked and PTA would accept any password.
- **A bind password is required whenever a bind DN is set.** An empty-password simple bind is the
  RFC 4513 "unauthenticated" bind: some directories treat it as anonymous and quietly return
  partial data. Validate rejects it for sync and PTA alike; no anonymous path exists.
- **StartTLS upgrades before any bind and fails closed.** `open → start_tls → bind`, on the
  service search connection and the PTA user-bind connection. A rejected upgrade is a `ValueError`
  ("directory does not support StartTLS") → 400 at save time; there is no plaintext fallback.
  `start_tls` + `ldaps://`/`use_tls` is a schema-level validation error so the wizard and API agree.
- **Plaintext LDAP is rejected in production** (`SIA_ENV=production`) unless
  `SIA_LDAP_ALLOW_PLAINTEXT=true`. The glauth demo on the compose network is the intended
  non-production use.
- **`tls_verify` defaults to true and off is loud.** `tls_ca_pem` accepts an inline PEM or a path
  (AD normally uses an internal CA). Disabling verification must survive until someone reads it:
  validate() carries a warning, and audit details carry "TLS certificate verification disabled".
- **The wizard derives the URL from the encryption select** (`none`→`ldap://:389`,
  `start_tls`→`ldap://:389`+`start_tls`, `ldaps`→`ldaps://:636`) instead of letting the user type
  a URL and separately tick boxes, so the mutually exclusive combination cannot be built.
- **PTA resolves the DN with the service account, then binds as the user on a fresh connection.**
  Zero or multiple matches fail with the same generic message as a wrong password; the service
  account is never used for the user bind; LDAP exceptions never leak into the 401 detail.
- **The username is LDAP-filter-escaped before the search.** Raw concatenation would allow a
  filter injection that could turn a login into a directory-wide search.
- **PTA lockout reuses the identity-level failed-login counter** (same thresholds as local
  login), keyed by the resolved identity so a directory user gets locked the same way.
- **PTA auto-provisions the app `user` row** (role from `SIA_PTA_DEFAULT_ROLE`, default
  `reviewer`) when `SIA_PTA_AUTO_PROVISION` is true (default). Without a row the session has no
  role; failing closed would make PTA unusable for a freshly synced directory.
- **The bootstrap admin always authenticates locally**, even when every profile is LDAP. Escape
  hatch so a misconfigured directory cannot lock everyone out; regression-tested.
- **glauth ships a committed self-signed demo cert.** glauth has no StartTLS and its image is
  distroless, so `generate-demo-cert.sh` runs on the host; `directory-ca.pem` is the CA the app
  trusts with `tls_verify=true`, which is what proves the private-CA path in the live smoke.
  Demo credential only.
- **`live_ldap_smoke.py` is reset-first and idempotent.** It deletes the LDAP sources it created
  before running so repeated runs don't accumulate duplicates and counts stay comparable.

## Phase C — Microsoft Entra ID (sync + OIDC SSO)

- **Graph connector authenticates with client credentials and caches tokens in process memory.**
  The cache is keyed by `(token_url, client_id)` so two sources against different tenants never
  share a token; it is never persisted and `clear_token_cache()` drops it in tests and after a
  config change. Access tokens are never logged.
- **The authority is the `/v2.0` metadata/issuer base; the oauth2 endpoints live under the tenant base.**
  `https://login.microsoftonline.com/{tenant}/v2.0` is what Microsoft publishes for OpenID
  discovery and the issuer, but the token/authorize/JWKS endpoints are one segment shorter:
  `.../{tenant}/oauth2/v2.0/{token,authorize}` and `.../{tenant}/discovery/v2.0/keys`.
  `EntraConfig` and `entra_oidc` derive those by dropping the `/v2.0` suffix.
- **Membership is read from the cheaper side.** `GET /groups/{id}/members` costs one request per
  group, `GET /users/{id}/memberOf` one per user; `_membership_mode` picks whichever is fewer
  requests. Both produce the same `{user_id: [group names]}` shape.
- **App roles are named per resource and disambiguated on collision.** Two service principals can
  both expose a role called `Admin`; the first keeps the bare name, the second becomes
  `Resource: Admin`, so entitlement names stay unambiguous in access profiles.
- **Graph `429` gets exactly one retry, honouring `Retry-After`.** Throttling is normal on large
  tenants; a bounded retry with the server's own backoff is enough without risking a retry storm.
- **OIDC lives in one dedicated module (`app/services/entra_oidc.py`) with small functions.**
  This is security-critical code: `build_authorize_url`, `exchange_code`, `discover`, `fetch_jwks`,
  `verify_id_token`, `map_identity` are each independently tested, and the router only orchestrates.
- **No home-grown crypto: PyJWT + cryptography verify ID tokens against the tenant JWKS.** RSA
  keys are resolved by `kid`, the algorithm is checked against the token header, and unknown keys
  or algorithms are rejected rather than guessed.
- **The raw `state` travels in the URL; a signed copy lives in an httpOnly cookie.** The callback
  compares the two in constant time and rejects a mismatch (`state_mismatch`). Signing the cookie
  copy prevents an attacker who can set cookies from inventing a state they later replay.
- **`state` is single-use.** `is_used` / `mark_used` make a captured callback URL worthless on
  replay (`state_replayed`), which complements PKCE rather than replacing it.
- **PKCE S256 + nonce are mandatory, and the nonce is bound to the code server-side.** The login
  attempt keeps a `state → nonce` map because the OIDC token request does not carry the nonce; a
  token whose nonce does not match the attempt is rejected (`invalid_nonce`).
- **The callback redirects to an SPA route, never renders tokens into HTML.** `/api/auth/entra/callback`
  validates everything, sets the httpOnly session cookie and 302s to `/auth/entra/callback`;
  failures 302 with a machine-readable `error=` code so the UI can toast without leaking detail.
- **Identity resolution on SSO is claim-based and fails closed.** `preferred_username` → `upn` →
  mail prefix gives the username; no usable claim is `no_identity`, and an unknown or inactive
  user is rejected unless auto-provisioning is on (the **Auto-provision users** setting, default true).
- **Entra SSO configuration is a DB-backed singleton, edited in the admin UI.** `auth_settings`
  (id 1) holds the tenant, client id, encrypted client secret, authority, redirect URL,
  auto-provision flag and default role. The `SIA_ENTRA_OIDC_*` variables are only a bootstrap
  fallback: the database row wins once an administrator saves a configuration in
  Settings → Single sign-on, and the default stack therefore starts with single sign-on off.
- **`APP_VERSION` derives from installed package metadata** (`app/core/version.py`), falling back
  to `pyproject.toml` and then a literal. `/api/health` can no longer disagree with the release,
  and a test asserts the equality.
- **One SSRF guard (`app/core/net.py`) covers every user-supplied outbound URL.** Entra authority,
  Graph base, OIDC discovery, `jwks_uri` and (later) the Web API base all go through
  `assert_outbound_url` before a request is sent, so the rule cannot drift per connector and the
  client secret is never transmitted to a refused target.
- **The guard is deny-by-default and resolves the host itself.** `https` is required, plain `http`
  only with `SIA_ALLOW_PRIVATE_URLS=true`; every A/AAAA record must be globally routable (RFC
  1918, loopback, link-local incl. `169.254.169.254`, CGNAT `100.64.0.0/10`, IPv4-mapped IPv6 and
  multicast are refused); an unresolvable host is an error, not a pass-through. `ipaddress` reports
  CGNAT as *not private*, so it needs its own explicit check — worth remembering for Phase D.
- **Demo overlays are the only place private URLs are allowed.** The base compose file defaults
  `SIA_ALLOW_PRIVATE_URLS=false`, so the guard is active for real deployments; the demo overlays
  (`compose.demo-api.yml`, `compose.mock-scim.yml`, `compose.mock-google.yml`) turn it on because
  their fakes live on a private compose-network address.
- **Tests stub DNS at the resolver seam, not the guard.** conftest patches `_resolve_all`, so the
  guard's own logic (scheme, mixed records, error text, cache) still runs in every suite while no
  test touches the network; `test_net_guard.py` supplies the addresses each case needs.
- **`SIA_ENTRA_OIDC_ENABLED` is a real tri-state setting, not a documented no-op.** Unset means
  "on when tenant, client id and secret are present" (the derived default, so an empty `.env` can
  never half-enable SSO), `false` is a kill switch that keeps credentials but hides the button and
  refuses the flow, and `true` never substitutes for missing credentials. The property is
  `entra_oidc_configured` so it cannot shadow the field.

## Phase D — Generic Web API sources

- **A Web API source is entirely declarative: `WebApiConfig` + `connector_secret`, no code.** A
  new system is onboarding data, not a pull request. The schema lives in `app/schemas/source.py`
  next to the file/LDAP/Entra configs so validation is one `model_validate` call at the edge.
- **Five auth types, one request path.** `none`, `basic`, `bearer`, `api_key` (named header) and
  `oauth2_client_credentials` differ only in how they decorate the request; after `_prepare` every
  strategy sends the same `Authorization`/header set, so there is exactly one place to audit.
- **OAuth2 client-credentials tokens are cached in process, keyed by `(token_url, client_id, scope)`,
  refreshed on expiry and on a 401, and never persisted or logged.** Mirrors the Phase C Graph
  cache so two sources against the same IdP with different scopes never share a token.
- **The secret is a single write-only string; the JSON config never carries a credential.** The
  UI sends `token`/`password`/`api_key`/`client_secret` in a separate `secret` payload, and
  `SourceOut` exposes only `has_secret` — the same rule as every other connector.
- **Four pagination strategies, each with an explicit termination rule and all bounded by
  `max_pages`.** `none` stops after one request; `limit_offset` stops on a short or empty page
  (the spec's rule); `cursor` stops when the cursor is missing; `next_link` stops when the link is
  missing and raises if the API repeats one. The hard ceiling means a paging bug can never spin
  forever, and every stop rule is table-driven tested.
- **`limit_offset` keeps the spec's short-page stop rather than second-guessing the API.** A short
  page is how nearly every API says "last page"; treating it as suspicious would warn on almost
  every sync. The cost is that an API ignoring the configured limit param silently returns a
  truncated set — mitigated by the live **Test configuration** preview (the admin sees the row
  count before saving) and the admin guide's troubleshooting note, not by weakening the rule.
- **`record_path` is JSONPath-lite, not full JSONPath.** Dotted segments, numeric indexes, bracket
  syntax and an optional leading `$` cover every real payload shape without a dependency. A path
  that resolves to a non-array is a hard error with the offending shape named, because an empty
  sync caused by a wrong path is far worse than a failed one.
- **Entitlement membership always comes from an account field; a catalog endpoint only enriches
  it.** A record's `roles`/`groups` field is the source of truth for *who has what*; the catalog
  supplies display names and descriptions. Keeping these separate avoids a second join at read
  time and works with APIs that have no catalog at all.
- **Records without a `native_id` are skipped and counted, never invented or dropped silently.**
  `entries_skipped` surfaces in the run stats and log so a mapping mistake is visible as a number,
  and the deletion guard still protects the accounts that did map.
- **The base URL, every redirect target and every `next_link` go through the one Phase C SSRF
  guard.** `assert_target_allowed` runs before each request, so a `next_link` cannot be used to
  hop to an internal host and the credential is never sent to a refused target. No second guard.
- **Redirects are followed manually with a bounded count and a per-hop guard check.** httpx's
  automatic following is disabled (`follow_redirects=False`) so every hop is visible, bounded
  (`MAX_REDIRECTS`) and checked, instead of a silent cross-host chain.
- **Responses are refused above `WEB_API_MAX_RESPONSE_MB` via `Content-Length`, and every request
  carries a configured timeout.** The header check is cheap and stops the obvious memory bomb
  without buffering a hostile body; the timeout keeps a hung API from pinning a worker.
- **The preview endpoint (`POST /api/sources/web-api/preview`) exists before the source does.**
  It runs the same `_prepare` + first-page request as a sync, maps up to ten rows and returns
  telemetry, so what an admin sees when testing is exactly what a sync will do — no parallel
  code path to drift.
- **The wizard's validator is split by step: connection checks on step 1, schema checks on step 2.**
  The first cut ran the `native_id`/entitlements checks against the connection step too, so
  **Continue** was permanently disabled and the type was unusable from the UI. Schema rules now
  run only on the step that owns the fields.
- **The Web API card uses the `Webhook` icon with a teal accent.** `Database` read as "file
  source" and `Globe` was already taken by Entra; a distinct glyph stops the four type cards from
  blurring together at a glance.
- **The demo API is a compose-profile service on the compose network only, with no host port.**
  It supports both limit-offset (`per_page`/`page`) and cursor (`paging=cursor`) paging over the
  same 45 users so one fixture exercises both strategies, and it enforces bearer *or* `X-API-Key`
  auth so the 401 path is testable. The overlay file is the only place private URLs are allowed.
- **Version bump to `0.4.0` across `pyproject.toml`, `package.json` and the fallback constant.**
  The existing release-hygiene test asserts all three agree with `/api/health`, so the bump cannot
  half-land.

## Phase E — Governance, campaigns and the polish pass

- **The audit chain head is a one-row compare-and-swap table, not a process-wide lock.** The Phase D
  host run proved the race: `append_audit` read the last hash and inserted, but the commit belonged
  to the caller, so two requests in the same second read the same predecessor and
  `GET /api/audit/verify` reported `first_bad_id`. An `asyncio.Lock` would not fix it — it does not
  survive `--workers > 1` and the commit still happens outside the lock. `audit_chain_head
  (id = 1, head_hash)` is claimed with `UPDATE ... WHERE id = 1 AND head_hash = :expected` *before*
  the entry is inserted, inside the caller's transaction, so row order keeps following chain order
  and a rolled-back caller leaves head and chain untouched. A losing writer re-reads and recomputes
  (bounded, 5 attempts, then raises: a lost entry is better than a corrupt chain). Migration 0003
  seeds the head from the current tail, so an upgraded deployment keeps verifying; the same seeding
  runs lazily for databases created without the migration. Explicit ids (the hash covers `id`) are
  reserved from `max(id) + 1` under the CAS, so contention leaves no gaps; on PostgreSQL the
  sequence is bumped to match. Covered by `tests/test_audit_chain_concurrency.py` (25 writers via
  `asyncio.gather`, repeated rounds, rollback, upgrade, exhausted retries).
- **`append_audit` sets `created_at` explicitly.** The hash is computed before the insert, so the
  column default has not run yet; `verify_chain` must see the same value the hash covered.
- **Campaign item generation is idempotent per campaign and only ever replaces *pending* rows.** A
  reviewer's decisions are the expensive artefact of a campaign; regenerating after a sync must not
  discard them. `generate_items` diffs held (identity, entitlement) pairs against existing items,
  inserts the missing ones and deletes pending items the identity no longer holds. Decided rows are
  kept even when the entitlement is gone, so the exported report remains a faithful record.
- **A campaign auto-completes when its last pending item is decided, and admins may complete one
  manually at any time.** This mirrors SailPoint's campaign closure behaviour and keeps the
  "completed" list meaningful without a scheduled job. `reopen` is offered for cancelled campaigns
  only — a completed campaign's decisions are an audit record and must not be rewritten.
- **`revoked` decisions require a non-empty comment (HTTP 400, not 422).** The brief specifies 400;
  enforcing it in the service (rather than a pydantic validator) keeps the contract stable and gives
  the UI an actionable error string.
- **Reviewer authorization is `campaign.reviewer_identity_id == user.identity_id` or admin.** Login
  accounts are linked to identities via `User.identity_id` (now settable through the users API), so
  a reviewer only sees and decides campaigns assigned to their identity. Reviewers can read
  campaigns (their landing page needs it) but every write route other than `decide` is admin-only.
- **The dashboard's campaign card and "top access profiles" are computed with grouped aggregates**,
  not per-row loads, so adding campaigns does not turn the dashboard into an N+1 query. A campaign
  counts as "due soon" when its due date is within seven days; overdue is reported separately.

## Phase F — SaaS role catalog and explainable privileged classification

- **The catalog is shipped, versioned data — not live discovery.** Every role is a row in a JSON
  file under `backend/app/data/role_catalog/`, loaded by an idempotent loader (validate → upsert
  by `(vendor_code, key)` → mark missing roles `retired_at`, never delete a linked role). No
  runtime code calls a vendor site. The alternative — scraping or calling vendor APIs at sync
  time — would make the privileged flag depend on a third party's availability, change log and
  terms, and would give an air-gapped deployment a different answer than a connected one. A human
  runs `scripts/build_entra_catalog.py` when Microsoft changes its page; `POST /api/catalog/reload`
  then shows the diff (`created / updated / retired / unchanged`). This mirrors SailPoint's
  "source-aligned" entitlement types, which are likewise imported as a customer-maintained
  dataset rather than discovered live.
- **The privileged flag is a visible rule, not a label.** Microsoft's `isPrivileged` semantics
  ("the role contains at least one sensitive resource action") are implemented with our own
  pattern list, `sensitive-actions.json` (`include` / `exclude` globs over `microsoft.directory`
  actions), because Microsoft does not publish the sensitive-action list. The rule set is served
  at `GET /api/catalog/rules` and rendered in the UI, so an auditor can disagree with a specific
  pattern instead of a black box. `privileged_basis` is one of `sensitive_action` (a pattern
  matched; `privileged_detail` names the matching actions), `vendor_marked` (the vendor text
  labels the role privileged — used for GitHub/Okta/Slack/Google where no action vocabulary
  exists), or `curated` (below). A non-privileged role carries no basis: the basis explains *why
  privileged*, and `null` is the honest answer otherwise.
- **A small curated set, each with a vendor sentence as rationale.** Eight roles grant broad
  access but contain no directory action that matches a pattern: Exchange, SharePoint, Intune,
  Teams, Dynamics 365, Power Platform, Windows 365 and Domain Name Administrator. They are marked
  `privileged_basis = "curated"` with the vendor's own description as `rationale` and are listed
  in the data README. The brief allowed up to ten; every privileged flag in the UI still traces
  to a single sentence.
- **Tenant overrides are a separate table, never an edit to shipped data.**
  `catalog_role_overrides (catalog_role_id PK, privileged, notes, updated_by, updated_at)`; the
  effective flag is `override ?? shipped`. A reload therefore cannot clobber an operator's
  decision, and the UI shows both ("shipped: privileged · overridden to not privileged"). An
  override does not retroactively clear `is_privileged` on linked entitlements: the flag is
  monotonic by design (next bullet), and a revoked privilege is a governance decision that the
  campaign flow records with a reviewer behind it.
- **A link only ever raises `is_privileged`; it never lowers it.** An entitlement flagged by an
  admin or by a previous classification keeps that flag after an override or an unlink — silently
  un-flagging access because of a data refresh is the failure mode the flag exists to prevent.
  Descriptions are filled from the vendor text only when empty (`Per <Vendor> <Product>:` … source
  link), so operator-written text is never replaced.
- **Pattern suggestions are recorded, previewed and applied by a human — never auto-linked.**
  `catalog_key` (confidence 1.0) and normalised exact name with a connector-type vendor preference
  (1.0) auto-link when `auto_link_enabled`; admin naming patterns (0.6) produce a *pending*
  suggestion with no privilege effect. Accepting promotes it to a `manual` link with full effects;
  dismissing sets `dismissed = true` so the same suggestion does not return on the next sync. The
  dry run (`POST /api/catalog/auto-link {dry_run: true}`) writes nothing. The sync hook runs
  `catalog.apply_to_source` after a successful apply and records one `catalog.apply` audit entry
  per run (`linked / flagged / suggested`); a catalog failure is logged and audited but never
  fails the sync.
- **Entra directory roles are ingested as `role` entitlements with a `catalog_key`.** The Graph
  connector reads `/users/{id}/transitiveMemberOf/microsoft.graph.directoryRole` and emits
  `name = displayName`, `entitlement_type = "role"`, `attributes = {role_template_id,
  assignment_type: "active", catalog_key: "microsoft-entra-id/<template id>"}`, so the link is
  made by the highest-confidence rule without any name matching. PIM eligible assignments are out
  of scope (the brief says so); only active assignments are shown.
- **Where the catalog appears in the UI is a decision about where decisions are made.** The Role
  Catalog page (`/catalog`, all roles; write actions admin-only) is the reference view, but the
  flag also surfaces in the entitlement drawer, the entitlements list (vendor-role column and
  filter), certification items (queue, items tab, decision modal, My Reviews — the badge names the
  catalog role and tooltips its description), the access-profile drawer ("Privileged via catalog")
  and the dashboard KPI ("n via catalog", "Privileged by vendor"). SailPoint shows the
  source-aligned type on the access item for the same reason: a reviewer who has to leave the
  campaign to understand *why* something is privileged usually does not.

## Phase G — Email: one modal for any SMTP setup, notifications by mail

- **Runtime is stdlib `smtplib` + `email.message.EmailMessage`, not `aiosmtplib`.** Blocking
  socket I/O is pushed off the event loop with `anyio.to_thread.run_sync`, one connection per
  pump batch, reconnect on failure. That keeps the dependency surface at zero (the brief requires
  a decision entry for any new runtime dependency) and gives exact control over `AUTH XOAUTH2`
  and a fail-closed STARTTLS. `aiosmtpd` is a **dev**-only dependency used by the in-process SMTP
  integration tests (plain, STARTTLS with a self-signed cert, implicit TLS, auth success/failure,
  recipient rejection, refused, timeout, XOAUTH2 with a fake token server and one refresh+retry).
- **Settings live in the database, with an environment fallback and an explicit hand-back.** The
  `email_settings` singleton (`id = 1`) is the effective config once saved (`source = db`); with
  no row and `SIA_SMTP_HOST` set, the effective config comes from `SIA_SMTP_*` (`source = env`,
  read-only in the modal, but *Test connection* and *Send test email* still work). Saving in the
  UI always creates the DB row. A new admin-only `DELETE /api/email/settings` deletes the row so
  an operator can hand control back to the deployment — without it the UI could never return to
  env mode. This fixes the Phase A/B behaviour where `PUT /api/settings` only mutated the
  process-global cached `Settings` and vanished on restart.
- **Private relay hosts and private IPs are allowed by design; the SSRF guard still applies to
  the OAuth2 token URL.** A self-hosted IAM will legitimately talk to `mail.internal.corp`,
  `127.0.0.1:1025` or a LAN Postfix, so SMTP is not gated by `allow_private_urls`. The one
  outbound **HTTP** request is the client-credentials token fetch, which keeps the standard
  `app/core/net.py` semantics (`SIA_ALLOW_PRIVATE_URLS` applies, exactly like every other
  user-supplied URL in the app).
- **`user@localhost`-style dev addresses are valid; everything else is still `EmailStr`.** A
  self-hosted deployment that relays through a LAN host or Mailpit needs `simplified-iam@localhost`
  and `ops@mailpit`, which pydantic's `EmailStr` rejects ("the part after the @-sign should have a
  period"). The validator accepts a domain without a dot only when it is ASCII alphanumerics,
  `-` or `_`, and runs the full `pydantic.networks.validate_email` check on every dotted domain.
  Because such a domain is not publicly resolvable it cannot be used to relay mail anywhere real.
  Garbage (`no-at-sign`, `@`, `user@`, `@domain`, `user@@x`, `user@bad domain`) still returns 422.
- **`dev_sink = outbox_only` marks the row `skipped`, never `sent`.** The log must stay honest: a
  message that was never handed to an SMTP server reads `skipped` with `skip_reason = dev_sink`.
  Faking `sent` with a synthetic Message-ID would make a delivery log useless for exactly the
  question it exists to answer ("did it leave the building?").
- **Reminders are deduped by a real unique key, not by a scan flag.** `dedupe_key` is unique per
  (`campaign_id`, `recipient`, `template_key`, `reminder_day`), so the scheduler can run twice,
  overlap, or restart mid-tick and no reviewer ever gets the same reminder twice. Launch,
  overdue-escalation and completion mails are keyed the same way.
- **A compare-and-set claim per message prevents a double send.** The pump claims each row with
  `UPDATE … WHERE status = 'pending'` (returning the claimed ids) before touching SMTP, so two
  workers — or two overlapping scheduler ticks — can never deliver the same row. Backoff is
  `1, 5, 15, 60, 240` minutes, then `failed` after 6 attempts.
- **The outbox context is redacted, and secrets never reach it.** `notify()` builds the context
  from template-safe values only; the connection secret and the OAuth2 client secret are never in
  `context`, `last_error`, audit details or logs. Errors are normalised to
  `dns | connect | tls | auth | refused | timeout | protocol | rejected` with one plain-language
  sentence each, so the delivery log explains *why* without leaking *what*.
- **Manual "Complete" with pending items sends `campaign_completed` too.** The brief requires it;
  the notification is emitted from the same service function the scheduler uses, so there is one
  code path and the frozen-time tests cover both entry points.
- **Secrets at rest are still plaintext in the DB — encryption is deferred to Phase J.** The
  secret columns are write-only over the API (`has_secret` / `has_oauth2_client_secret`, never
  values), masked in audit details, and excluded from the outbox context, but the column value is
  not encrypted. Phase J (security hardening) owns at-rest encryption; noting the deferral here
  so it is a recorded decision and not an omission.

## Phase H — Who decides, who acts, and who is never asked about themselves

- **Precedence is strict top-wins, and a missing value is *not* back-filled.** An identity's
  attributes come from the highest-precedence authoritative source in which it has a correlated
  account; a lower source never writes attributes, and a field the top source leaves empty stays
  empty (an empty value at the top even **clears** a stale one). Provenance beats completeness:
  if `department` could come from either source depending on which happened to have a value, the
  identity detail could not say where a value came from, and a reorder could silently mix two
  sources on one row. `attribute_source_id` on the identity is therefore always a true statement.
- **Sync and recompute share one code path (`apply_profile`).** A reorder is a migration that
  replays exactly what a fresh sync of the winning source would have written, so the two can never
  drift. The reorder is a two-step `preview` → `confirm` (`GET`/`PUT /api/settings/identities/
  precedence`) because it rewrites every identity; the preview reports how many rows change
  attribute source and manager, and the migration is refused above 100 000 identities (self-hosted:
  run it in a maintenance window instead). Reorders and the authoritative flag flip both
  **normalise** the order so every authoritative source has exactly one position, and deleting or
  clearing the authoritative flag on the top source promotes the next one with the same recompute.
- **The manager lock is a one-field exception.** Only `manager_identity_id` can be locked by hand
  (an org decision the HR feed does not know). Every other attribute stays source-owned; a locked
  manager survives recompute and sync until **Unlock** hands it back. Keeping the exception narrow
  means the precedence rule stays explainable: "everything except a locked manager comes from the
  top source".
- **Routing is a pure function with a recorded trail, not an if-chain in each caller.**
  `resolve_route(db, roles, identity, source, exclude_identity_id, other_identity_id, …)` walks
  an ordered list of roles and returns the first that resolves to somebody who is **not** the
  excluded person; every skipped role carries a `reason` (`no technician`, `is the person under
  review`, `already has the maximum open tasks`). The result (`role`, `identity_id`,
  `is_admin_fallback`, `roles_tried`, `skipped`) is stored on the task/item as `route_used`, so
  "why did *they* get this?" is answered from the record and not from a reconstruction.
  `administrator` resolves to `identity_id = None` (any admin) and is always resolvable.
- **Routes are data, with strong seeded defaults.** `routing_settings` is a singleton
  (`GET/PUT /api/settings/routing`, audit `routing.settings_update`) seeded with
  `technician → source_owner → administrator` for revokes, `manager → source_owner` for approvals
  and `technician → administrator` for fulfilment (Run 2), `fallback_to_admins = true`,
  `allow_on_behalf = true`. A campaign may override the revoke route per instance
  (`revoke_route`, `route_other_identity_id`); the create modal starts from the default. Approval
  and fulfilment routes are *stored now* so Run 2 reads one settings row instead of inventing a
  second mechanism.
- **`allow_self_review` is a campaign flag whose default comes from the settings at creation.**
  The independence check reads the *campaign* (`campaign.allow_self_review` or an approved
  override), never the global setting, so tightening the global default later cannot retroactively
  unlock an in-flight campaign. `CampaignCreate.allow_self_review` is `Optional`: `None` inherits
  the routing default, `False`/`True` are explicit. The UI always sends the value it shows.
- **Independence is enforced at decision time, for admins too, item-aware.** `ensure_can_decide_item`
  requires the actor to be the item's effective assignee or an admin, **and** refuses
  `item.identity_id == actor` with `403 self_review_requires_override` unless the campaign allows
  self-review or an approved override exists. An admin account is still a person; exempting it
  would make the rule decorative. Generation auto-reassigns a self-review item to the manager
  (reason `self-review: assigned to the manager`) or locks it when there is no manager.
- **One `self_approval_overrides` table for both reference types.** `reference_type ∈
  {campaign_item, access_request_approval}` + `reference_id` with a unique constraint on the pair
  (one live request per item), `status ∈ {pending, approved, rejected}`. A second table for Run 2
  would duplicate the request → decide → notify → audit lifecycle; the discriminator costs one
  column. The requester is notified on the decision. **An admin cannot approve their own override**
  (403) — the one case where "admin can do anything" would defeat the control. A rejection keeps
  the item locked and the UI offers **Reassign** instead.
- **Reassignment never targets the person under review, and "other" is an identity, not text.**
  `target_role ∈ {manager, source_owner, technician, other}` is resolved through `resolve_route`
  with `exclude_identity_id = item.identity_id`; a resolution that lands on the reviewee is a
  `400` with a plain sentence, and `other` requires an existing `identity_id` (422/400) so the
  item can never point at a name nobody can log in as. History lives on the row
  (`reassigned_from_identity_id`, `reassigned_by/at`, `reassignment_reason`), the new assignee is
  notified in-app and by mail, and the audit row is `review.reassign` with from/to/reason/actor.
  The brief's path `POST /api/campaigns/{id}/items/reassign` and `POST /api/reviews/reassign`
  share the service; the former answers `404` for an item of another campaign.
- **The assignee lives on the item, not only on the campaign.** `campaign_items.assignee_identity_id`
  (null = the campaign reviewer) is what a reassignment or the self-review auto-reassignment
  writes; the reviewer on the campaign stays as created. Queues, counts and the independence
  check all read `item.assignee_identity_id or campaign.reviewer_identity_id`, so one campaign
  can hold items for the reviewer, their manager and a technician at once, and a decision is
  judged against whoever actually holds the item.
- **A revoke is a decision; the removal is a task — never a write-back.** Every revoke opens
  exactly one `remediation_task` (`kind = remove`, idempotent on `campaign_item_id`) routed by
  the revoke route with the reviewee excluded. The task carries the evidence (decided by/at,
  comment, accounts, assignee, every note and timestamp) and is closed by the technician (never
  the identity — `403 self_remediation_requires_override`) or **verified by the next sync**: access
  gone → `detected` / `verification = removed`; still held → `verification = still_present`. Each
  transition notifies the assignee exactly once because the state machine only fires on the
  change (`open → detected`, `done → still_present`); a later sync of an unchanged task is
  silent. "Still present" is a first-class state because a revoke that was *claimed* done but is
  still live is exactly the finding an auditor needs.
- **`max_open_per_identity` skips, it never blocks a revoke.** A revoked access must produce a
  task even when the technician is busy: at open time an at-capacity assignee is skipped like any
  other unresolvable role (reason recorded, the task goes to the next role — usually the
  administrators), whereas a *manual* reassign onto a full assignee is refused with
  `400 assignee_at_capacity`, because a person chose that target and a silent move would hide the
  choice. Capacity counts `open` + `detected` tasks.
- **Notification policies are rows, repeat units include `minutes`, and every message has a
  deep link.** `notification_policies` are seeded per event (`certification_review_pending` 7 d,
  `certification_overdue`, `remediation_open` 3 d / escalate after 3, one-shot `reassignment`,
  `self_approval_override_pending`, and the two access-request events) and editable in the Email modal's
  **Notifications** tab. `repeat_unit ∈ {minutes, hours, days, weeks, months}` — self-hosted
  demos and smoke runs need sub-day repeats, and the same unit list serves real deployments.
  `action_link()` builds the absolute URL from `app_base_url` (default `http://localhost:8095`)
  to the page that *acts* on the item (`/campaigns/{id}`, `/reviews`, `/my-tasks`,
  `/remediation/{id}`, `/approvals`), so a mail is a way in, not just a notice. A policy closed
  by an action (`close_all_for_reference`) stops the schedule; `max_repeats` stops a reminder
  that nobody acts on and escalation goes to the administrators.
- **Three affordances are the whole UI of independence: the **Reassigned** chip, the **locked**
  banner and the admin **Overrides** tab.** They cover every state: reassigned (history tooltip),
  locked (request override / reassign) and pending override (approve / reject with a note, pending
  first). Nothing is hidden behind a role the user does not have — the banner is shown to the
  person who is blocked, with the two ways out on it.
- **Migration `0008_governance_routing.py`** adds `routing_settings`, `self_approval_overrides`,
  the identity profile/precedence columns, `Campaign.revoke_route / route_other_identity_id /
  allow_self_review / reminder_policy`, the `CampaignItem` reassignment columns, `remediation_tasks`
  and `notification_policies` / states — one migration because the phase is one feature (who acts)
  and the FKs between them are created together.

## Phase H run 2 — Access requests: parallel approvals, locked rows, grants as tasks

- **A request is one row with one approval row per role, created up-front and decided in
  parallel.** The route is the profile's (`approval_route`, null = the default approval route) and
  the rows exist from submit time, so the routing preview, the request detail and the queue all
  describe the same shape, an approver never waits on a step that is not theirs, and the
  "who approves" sentence in the request modal is a promise the service keeps. A rejection rejects
  the request (the other open rows are skipped); `approved` is reached only when no row is pending
  or locked. Statuses: `pending_override | pending | approved | rejected | cancelled | fulfilled`
  — `pending_override` is a real status, not a flag, because the queue, the KPI chip and the
  admin's *Locked* tab all need "waiting for an override" as a first-class thing to list.
- **Self-approval is locked, never silently skipped.** Run 1's certification reassigns a
  self-review item to the manager, which is fine for one reviewer. For a request, a role that
  resolves to the **recipient or the requester** becomes a `locked` row (`skip_reason =
  "self-approval: needs an override"`) and a `self_approval_overrides` row of the reserved
  `access_request_approval` type is opened for the administrators — the request is
  `pending_override` until an admin decides. Approve → the row is `pending` again and that person
  may decide (the decision carries `override_id`); reject → the row is `skipped` and
  `fallback_to_admins` appends an administrator row, else the request is rejected. Silently
  dropping the row would let a manager's own request through with fewer approvals than the route
  promises, and silently reassigning it would change who approves without anybody choosing that.
  A locked row can still be **reassigned** — the two exits are shown on the banner.
- **An approval is a grant task, not a write-back.** The approved request opens a
  `remediation_tasks` row of `kind = grant` routed by `default_fulfilment_route`
  (`technician → administrator`) with the recipient excluded — the person whose access it is
  never closes their own grant (403), and when the technician *is* the recipient the task falls to
  the administrators. The task carries the entitlement checklist and the requester's
  justification; `done` by the assignee → `fulfilled`; the **sync-end hook detects** the grant when
  the recipient holds every entitlement of the profile (a partial hold leaves the task open, so
  "half granted" is never reported as granted); an admin cancel of the task cancels the request.
  Reusing Run 1's task table, routing, capacity rule and verification hook means a grant and a
  revoke are the same operational shape for the technician: one queue, one page, one kind filter.
- **Exclusions are computed against the recipient and the requester, and reassignment shares the
  rule.** `resolve_route(..., exclude = {recipient, requester identity})` is called for the
  preview, at submit and on reassign, so the three can never disagree, and a reassign target
  that is the recipient or the requester is a 400. Dedupe (`manager == source owner → one row`)
  is applied before the rows are inserted, so the UI's chips and the rows match.
- **Rules that are enforced before any row exists.** Inactive profile / not requestable → 400;
  a login without a linked identity → 400 with a sentence saying what to do; recipient inactive →
  400; already holds every entitlement → 409 `already_has_access`; one open request per
  (identity, profile) → 409 `duplicate_open_request`; `max_open_per_identity` → 400
  `too_many_open_requests`; justification when required → 400. Failing early keeps the audit log
  free of requests that were never real, and the modal shows the reason inline.
- **Notifications reuse Run 1's policies and Phase G's outbox.** Approvers and the grant assignee
  get `access_request_approval_pending` / `access_request_fulfilment_pending` (first occurrence
  on submit / on approval, repeats by the policy — a profile may override the repeat), one-off
  `request_approved|rejected|cancelled|fulfilled` mails go to the recipient, and every state
  closes on decision / fulfilment / cancel. Dedupe keys are per approval row / task / event, so a
  re-run of a scan never double-mails, and the bell carries the same deep link as the mail.
- **Reviewers are the requester persona.** The SPEC's `reviewer` is "own reviews + own profile"
  and the person who requests access, so `GET /api/identities` returns their linked identity and
  their reports, `GET /api/identities/{id}/entitlements` their own identity only, and
  `GET /api/access-profiles` the active, requestable profiles — the picker's scope. Admins and
  auditors keep the full lists. Without this the request modal and My Access were a 403 for the
  role that needs them most.
- **Migration `0010_access_requests.py`** adds `access_requests`, `access_request_approvals`,
  `access_request_comments`, the `AccessProfile` route/request columns and `remediation_tasks.kind
  = grant` + `access_request_id`; `down_revision = "0009_catalog_enablement"`. The audit chain is
  untouched (`request.create|decide|cancel|comment|fulfilled`, `approval.reassign`,
  `remediation.open`,
  `override.request|decide`), and the concurrency test runs after it.

## Phase F2 — Ten vendors, per-vendor enablement, custom roles

- **The vendor set is ten, and the brief's first fallback replaced Zoom.** Atlassian, GitLab,
  Datadog and Zendesk were built from their current official pages (two of the brief's starting
  URLs 404 — Atlassian's account-roles pages and Zendesk's "Assigning roles to agents" — so the
  vendor's live role reference was used instead). Zoom's help center answers HTTP 200 with a
  JavaScript shell (`Loading…`), its search API returns 404 and the text renderer returns the
  same shell, so its role list cannot be quoted or summarised without inventing it; the brief's
  first fallback, **AWS managed policies for job functions**, is the tenth vendor. Every
  substitution and fetch date is recorded in the data README; the ten files total 250 roles.
- **New vendors ship disabled; `enabled_by_default` is applied on first sight only.**
  `CatalogVendor.enabled` (migration `0009`, backfilled by re-running the loader, indexed) is
  seeded from the file's `enabled_by_default` (default `true`; `false` for the five F2 vendors) and
  never written again by a reload: a tenant's choice outlives every data refresh, and a vendor
  that ships for the first time appears in "Available vendors" until an administrator opts in.
  `schema_version` stays `1` because the field is additive with a default. The loader discovers
  `*.json` files (except `sensitive-actions.json`) so adding a vendor is adding a file.
- **"Disabled" is one query predicate, not a deletion and not a re-sync.** `active_role_clause()`
  (not retired **and** vendor enabled) is reused by every read surface — role lists and detail,
  suggestions, auto-link at sync and on demand, link creation, link summaries and the
  entitlement catalog card, the dashboard KPI and `role_counts_by_privilege`, access-profile
  pickers, reviewer badges, the CSV export and `catalog_meta.role_count`. Privileged inheritance
  is computed at read time like `_effective_expr`: an entitlement whose privilege rests only on a
  dormant link reports `effective_privileged = false` while its stored `is_privileged` is kept, so
  disabling a vendor needs no sync and re-enabling restores the classification instantly.
  Dormant links are hidden from the entitlement's `catalog` summary (the UI shows the amber
  "dormant" state from `is_privileged && !effective_privileged`); the rows stay in the database.
- **Enabling is importing; disabling is audited as a count of what went dormant.**
  `PATCH /api/catalog/vendors/{code}` (admin; 403 otherwise, 404 unknown, idempotent no-op on
  the current state) runs the existing auto-link **scoped to that vendor** on enable and audits
  `catalog.vendor_enabled {vendor, roles, privileged, links_created}`; disable audits
  `catalog.vendor_disabled {vendor, roles, dormant_links}`, where `dormant_links` counts every
  non-dismissed link to the vendor's roles — including pending pattern suggestions, which are
  stored link rows with no privilege effect. On a tenant with no `catalog_key` attributes the
  naming-pattern rule records suggestions rather than links (`links_created = 0`): that is the
  Phase F rule ("patterns are suggestions, applied by a human"), so the enable toast reports the
  suggestion count too and the admin accepts them from the Linking tab.
- **Custom roles are rows with `origin = "custom"`; the loader never touches them.**
  `CatalogRole.origin` (`native` | `custom`, indexed) plus `created_by / created_at / updated_at`
  (same migration). The loader's upsert and `_mark_retired` skip custom rows, so a reload can
  neither overwrite nor retire a tenant's role. `key` is the admin's slug (generated from the
  name, editable) under the existing per-vendor unique constraint — a duplicate key *or* name
  is a 409. `privileged_basis = "custom"`, and a privileged role must carry `privileged_detail`
  (or `rationale`) or the API answers 422: the classification stays explainable. Defaults:
  `category = Other`, `tier = other`, `is_default = false`, `source_url = ""` (the link is
  hidden), `attributes` an editable key/value list stored as JSON like native roles. Native roles
  stay read-only apart from the override: `PUT`/`DELETE` → 403 `native_role_read_only`.
- **The UI tier vocabulary names levels; the stored vocabulary is unchanged.** The brief names
  tiers `tier0 / tier1 / tier2 / other`; the shipped data and every API payload use
  `owner / admin / member / other`. Custom roles store the same vocabulary and the modal, the
  role list and the drawer label it **"Tier 0 · owner", "Tier 1 · admin", "Tier 2 · member"** —
  one vocabulary in the database, the brief's words on screen, no migration of shipped data.
- **Delete confirmations are in-app modals.** The custom-role delete (and the vendor toggles)
  use the design system's `Modal`, not `window.confirm`: a native dialog cannot be captured,
  styled or read by a screen reader consistently. The delete modal states the linked-entitlement
  count and that each entitlement keeps its privileged flag (the link-never-downgrades rule).
- **Migration `0009_catalog_enablement.py`** adds `catalog_vendors.enabled` (+ index),
  `catalog_roles.origin` (+ index) and the custom-role audit columns, and seeds by calling the
  loader itself so an existing tenant gets the five new vendors (disabled) and the `enabled`
  value of the five it already had in one upgrade. `down_revision = "0008_governance_routing"`.

## Phase O — Connector pack: SCIM 2.0, Google Workspace, HR feeds

- **SCIM groups are never privileged by rule; the flag is a manual override or a catalog link.**
  RFC 7644 groups carry no administrative semantics — `admins@example` and `all-staff@example`
  look the same to the connector — so any heuristic would be a guess that either under-reports
  real admins or flags half the directory. The connector sets `is_privileged=False` on every
  group (`scim_mapping`), the existing `is_privileged` override and the role-catalog link remain
  the two ways to mark one, and the admin guide says so next to the entitlement table.
- **Google privileged = `isAdmin` or `isDelegatedAdmin` or an assigned privileged role (the
  built-in super-admin role, `isSuperAdminRole`).** Unlike a SCIM group, a Directory role has a
  vendor-defined meaning, so `role_is_privileged` trusts `isSuperAdminRole` / the `superadmin`
  role id (and a small named list), `apply_role_privilege` folds the admin flags into the
  **account's** `is_privileged` attribute, and the aggregation step only ever raises the flag
  (`aggregation.py`: `if entry["is_privileged"]: entitlement.is_privileged = True`) — a sync
  can never lower it, so an admin's override survives every re-read.
- **HR `employment_status` drives the identity lifecycle through one pure function,
  `precedence.lifecycle_from_status`.** The HR template pins `is_active` ← `employment_status`
  and `status` ← `employment_status` (`test_hr_feed_template` keeps both in step with the
  function). `active`, the other employed statuses (`sabbatical`, `secondment`, `probation`) and
  anything containing *leave* stay active (`lifecycle_state = leave` for the latter); `terminated`
  / `fired` / `dismissed` map to `terminated` and inactive; anything else is inactive; **an empty
  status leaves the identity untouched** so a feed without the column cannot deactivate a whole
  workforce. Leavers keep their accounts and history — the connector reflects a leaver, it does
  not disable the account (that is the source system's job).
- **Paging follows the protocol, not one shared rule.** SCIM is `startIndex`/`count` with
  `totalResults` authoritative when the server publishes it (continue until the next
  `startIndex` passes it, so a server that narrows pages below `count` still yields every
  resource); without a total an empty or short page ends the walk, and a page that does not
  advance `startIndex` ends it too (loop guard). Google is `nextPageToken` until the token is
  missing. Both reuse the Web API connector's `MAX_PAGES` ceiling, timeout, response-size cap,
  manual bounded redirects and the one SSRF guard rather than growing a second HTTP stack, and
  the OAuth2 grant is the Web API connector's own (token cached, refreshed on expiry and once on
  a 401). The short-page stop stays the spec's rule for the same reason as Phase D: a short final
  page is normal, so warning on it would fire on nearly every real sync — truncation is shown by
  the Test configuration preview row count instead.
- **Group membership is read from the user by default and from the group on request.** RFC 7644
  allows either; most IdPs publish `groups[]` on the user (one request per page), some leave it
  empty and only expose `members[]` per group (one request per group). `group_membership =
  user_groups | group_members` is a one-word config choice with a wizard control, and the mock
  serves both shapes so the two code paths are exercised by tests and the live smoke.
- **The Google Workspace key is the whole service-account JSON file, as one write-only secret.**
  The connector needs `client_email` and `private_key`; asking for two fields invites a paste
  error and the file already has both. The secret lives in `DataSource.connector_secret`, the
  config model is `extra="forbid"` so the key can never leak into `connector_config`, the UI
  replaces the textarea with a masked `•••• · N characters loaded` view, and the mock verifies
  the RS256 assertion with the real public key and only accepts tokens it issued — a forged
  `ya29.` bearer is a 401, so the token step is a real gate, not a formality.
- **No live Google, Workday or SuccessFactors tenant was used; the shapes were validated against
  recorded fixtures and compose-network mocks.** The brief allowed recorded fixtures alone; the
  mocks (`deploy/mock-scim`, `deploy/mock-google`) went further so the live smokes exercise the
  real connectors end to end (paging, membership, roles, secrets, RBAC, audit) on the compose
  network only — `expose:` with no host port, and the only place `SIA_ALLOW_PRIVATE_URLS=true`
  is set is the overlay file. The admin guide and the presets say "recorded shapes, check the
  preview rows" rather than promising a tenant.
- **Presets are admin-only and pre-fill a Web API source; they never carry credentials.** A
  preset is a JSON document (endpoint, mapping, paging, notes) applied by the frontend to the
  same `WebApiConfig` the wizard builds — there is no preset-only code path in the connector.
  `GET /api/sources/presets` requires the admin role like the rest of source administration, and
  the Workday (`limit_offset`, `limit` / 1-based `page`) and SuccessFactors (`odata_next_link`
  following `d.__next`) documents pin the paging recipe a tenant really needs.

## Phase I — separation of duties and risk (v0.10.0)

- **Preventive checks run at grant time and never write a violation.** `check_additions` computes
  the *hypothetical* effective access (current ∪ added) and returns the conflicts; a `block`
  policy refuses the grant (409 with the flat `{policy_id, policy_name, severity, enforcement,
  evidence}` list) and a `warn` policy lets it through, persisting the same list as
  `access_requests.policy_flags`. Violations are only materialised by the evaluator once the
  access actually exists — the what-if check and the evaluation are two separate code paths so a
  rejected request leaves no residue.
- **One violation row per (policy, identity); a conflict that comes back reopens it in place.**
  The brief pins `UNIQUE (policy_id, identity_id)`, so "reappears → new open row" is realised by
  clearing the resolved row back to `open` (fresh `first_seen_at`, cleared acknowledgement) rather
  than inserting a second row. Risk signals are different: their active-row uniqueness is a
  *partial* index (`WHERE resolved_at IS NULL`), so a signal that disappears resolves its row and
  a signal that comes back is a genuinely **new** row (the brief's "recreate when it reappears").
- **Effective access is entitlement ids held through *active* accounts only.** An access-profile
  member of a side matches when *every* entitlement of the profile is held (Phase E membership
  semantics); a catalog-role member matches on any linked entitlement, counting only
  `dismissed IS FALSE` links on roles passing `active_role_clause()`. Custom roles (no connector
  key) are referenced by `catalog_role_id`.
- **Evidence is a parallel per-side list.** `evidence = {side_a: [{entitlement_id,
  entitlement_name, matched_via}], side_b: [...]}` — each side independent, so a violation is
  explainable as "held X through <member> and Y through <member>" without a cross-product.
- **`account_type` is a nullable manual flag: `None` = auto.** The risk engine classifies an
  identity as service when the flag is `service` (wins), as person when the flag is `person`
  (wins over a matching name pattern), and by the configured patterns otherwise. A non-nullable
  "default person" could not express "manual person overrides a pattern", which the brief's tests
  require; `None` is the sentinel and the API displays it as `person`.
- **Risk score is cached on the identity, computed from the active signals.** `min(100, Σ signal
  scores)`, level from `medium_threshold` / `high_threshold`, written to `risk_score` /
  `risk_level` / `risk_evaluated_at` on every evaluation so `/api/risk` sorts and filters without
  recomputing. The cached columns are safe for the precedence recompute (they are derived, not
  source-supplied); `account_type` is a manual flag and is excluded from recompute.
- **Risk settings re-evaluate every identity on save.** The brief left "on save vs on Evaluate
  now" open; saving runs `evaluate()` so the list the administrator returns to already reflects
  the new thresholds, and `POST /api/risk/evaluate` remains for a manual re-run.
- **Activity data is read from `Account.attributes`, never a column.** `activity_attribute` +
  `activity_format` (added to every `CONNECTOR_CONFIG_MODELS`, which are `extra="forbid"`) name
  the attribute and how to parse it; `auto` tries ISO 8601, `YYYY-MM-DD`, Windows FILETIME
  (18-digit, 100 ns since 1601) and Unix seconds. An unreadable value is *unknown*, never "now" —
  an unreadable timestamp must not make an account look active. Per-type defaults: Entra
  `lastSignInDateTime` (flattened from `signInActivity`), Google `lastLoginTime`; LDAP / SCIM /
  file / Web API start unset (unknown).
- **A leaver is `lifecycle_state ∈ (inactive, terminated)` or `is_active = false`.** `leave` is
  employed-on-leave (`precedence.lifecycle_from_status`) and never a leaver — the brief's
  `∉ (active, prehire)` would flag every employee on leave as high-risk.
- **Starter policies are examples, not vendor mandates.** `starter-sod.json` ships ≤ 4 inactive
  (`is_example: true`) policies built on Phase F catalog roles with a one-paragraph rationale;
  the migration loads them idempotently and the UI offers "Use example". They encode a *reading*
  of the vendor role sets, not a claim that the vendor mandates a specific split.

## Phase J — Campaign templates, recurrence, scheduled reports and the scheduler (v0.11.0)

- **Manager templates create one campaign per manager, not one per reviewer item.** A "each
  manager reviews their own team" template groups the in-scope identities by
  `manager_identity_id` and starts a campaign per manager whose `scope.identity_ids` is that
  team, the manager as reviewer. Per-item reviewers would produce hundreds of near-empty
  campaigns and break the campaign-level reviewer/due-date model; one campaign per manager keeps
  the Phase E campaign lifecycle intact. Identities without a manager go to the fallback
  reviewer's campaign (skipped and listed in the run summary when no fallback is set); zero-item
  campaigns are not started because `start_campaign` already refuses them.
- **Scheduler leases complement, never replace, row-level claims.** A per-job lease (CAS on
  `scheduler_leases`, 2 × tick TTL, renewed on completion) only prevents two app processes from
  running the *same tick job*; the sync claim, the outbox CAS claim and the unique
  `scheduled_for` keys still guarantee *rows*. Leases cannot make row creation idempotent (a
  process can crash after running a job but before releasing), so every job keeps its own
  idempotency key.
- **Report mail links, never attachments.** The Phase G sender stays `text/html` only, so a
  scheduled report's recipients get the row count, the first ten rows as a table and a link to
  `GET /api/reports/runs/{id}/download` — no CSV attachment. This keeps one mail path (no MIME
  multipart in the outbox) and one authorisation model (the link requires an authenticated
  admin/auditor session, where a mailed attachment would leak the CSV to a forwarded mailbox).
- **Schedules are stored and computed in UTC, shown in the browser's local time.** `time_of_day`
  is a UTC "HH:MM"; `next_run_at` is computed in UTC and the UI renders it with
  `toLocaleString()`. Storing wall-clock local time would drift across DST and make the
  idempotency key (a UTC instant) ambiguous; the browser owns display-timezone conversion.
- **One-shot templates reuse `next_run_at`.** `recurrence = none` sets `next_run_at` to null, so
  a one-shot is run via "Run now" or by setting `next_run_at` in the editor (a single scheduled
  date). A separate `first_run_at` field would be a second "when" to reconcile against the
  recurrence math.

## Phase J run 2 — Production readiness → 1.0.0

- **Postgres is the production database; SQLite stays the small-team default.** Two databases are
  not two code paths: the model layer stays dialect-neutral, and the few dialect-specific needs
  (audit id sequence on Postgres, JSON/boolean/datetime storage, partial-unique behaviour, the
  batch-migration limitation on SQLite) live either in the service layer or behind
  `dialect.name` checks in the migrations. SQLite remains the zero-config default for a
  single-machine install, so a first-run operator gets a working app without standing up a second
  service; the readiness card nudges SQLite (and Postgres+worker) to the recommended topology.
- **Test parity via `SIA_TEST_DATABASE_URL`, per-test schema.** When the env var is set, the
  session-scoped `engine` fixture points at a throwaway Postgres database and resets the whole
  schema per test (`DROP SCHEMA public CASCADE` then `create_all`) — `drop_all` cannot order a DROP
  across the app's unnamed circular foreign keys on Postgres, and recreating the schema is faster
  than dropping/recreating ~40 tables. `create_all` is deliberate: the migration walk test already
  proves Alembic, and re-running 13 migrations per test would dominate the suite runtime. Unset,
  the fixture is the SQLite file it always was.
- **AES-GCM with column-bound AAD.** `SIA_SECRET_KEY` (SHA-256 → the AES key) is already required
  in production, so encryption reuses the operator's existing secret rather than a second one; the
  AAD is the `table:column` context so a ciphertext cannot be moved between columns. The
  `enc:v1:` prefix keeps legacy plaintext rows readable, and the startup sweep re-encrypts them —
  no migration revision, because the columns do not change type.
- **Metrics without a client library.** Prometheus text exposition is a small, well-specified
  format; a hand-rolled renderer (counters, bounded-bucket histograms, gauges) is ~270 lines and
  adds no dependency. Route labels are the route *template* (never a raw path), and status is
  bucketed to `2xx`/`3xx`/`4xx`/`5xx`, so label cardinality is bounded by the route table.
- **The CSP is self-only with `'unsafe-inline'` for styles only.** The built Vite bundle needs no
  inline scripts or external origins (React's inline `style` attributes need the style exception);
  `script-src 'self'` stays strict. Vite's dev server is untouched because the header middleware
  runs inside FastAPI, not the dev proxy.
- **The migration lock is `pg_advisory_lock` on Postgres and nothing on SQLite.** Two replicas
  booting at once could both run Alembic; Postgres serialises them on a constant advisory-lock
  key. `execute()` autobegins a transaction, so the lock SELECT must be **committed** before
  `run_sync` — otherwise the open transaction wraps the migration transaction and the connection
  context's exit rolls it back, silently wiping the whole upgrade (the "relation does not exist"
  first boot). SQLite needs no explicit lock — its own file lock plus `PRAGMA busy_timeout` makes
  the second booter wait, and `alembic_version` is already idempotent. `SIA_RUN_MIGRATIONS=false`
  lets an operator leave migrations to the worker.
- **Client-supplied datetimes are normalised to naive UTC at the schema boundary (`NaiveUTC`).**
  The columns are `DateTime` (SQLite) / `timestamp without time zone` (Postgres), and asyncpg
  rejects a tz-aware value with "can't subtract offset-naive and offset-aware datetimes". Rather
  than change every column to `timestamptz` (a schema migration), the handful of client-editable
  datetime fields (`campaign.due_at`, `template.next_run_at`, `sod.until`) are typed
  `Annotated[datetime, AfterValidator(_naive_utc)]` so an aware ISO string is converted to UTC and
  stripped to naive on the way in; naive input passes through unchanged. Server-set timestamps
  already use the naive `utcnow()` helper, so both dialects store the same value.
- **A backup is the database plus uploads, never the key.** The secret key (or the install
  `secret.key`) is deliberately excluded so a leaked backup does not also leak the decryption key;
  the restore docs call this out. SQLite backup uses `VACUUM INTO` for a transactionally
  consistent copy while the app keeps serving; Postgres delegates to `pg_dump` in the db container
  because that is the canonical, tested path and stays consistent without stopping the app.
- **Production-mode validations refuse to start, readiness only scores.** Hard failures
  (missing `SIA_SECRET_KEY`/`SIA_TRUSTED_HOSTS`, too-short bootstrap password) abort boot in
  production because a deploy that starts insecure is worse than one that does not start; softer
  risks (SQLite, plaintext LDAP, an unchanged `admin` password, a stale backup) are surfaced on
  the Settings → Production readiness card with links to the admin guide.
- **`react-router-dom` 6 → 7 to clear `npm audit`.** The 6.x line carries an open-redirect,
  constructor-injection and ReDoS advisory with no patched 6.x release; `react-router-dom` v7 is
  a drop-in re-export of the same v6-style API (`Routes`/`Route`/`Link`/`useNavigate`/`Outlet`),
  and the app uses no removed API. A version bump of an existing dependency, not a new one — it
  takes `npm audit --audit-level=high` from two findings to zero.

Phase K (email templates & notification rules):

- **Rich variables render per medium with an `_html` sibling.** `entitlements_table` carries a
  plain-text value under the normal key and a template-generated HTML fragment under
  `entitlements_table_html`. `safe_format` gains a `medium` argument (`"text"` default, `"html"`);
  HTML rendering inserts the `_html` sibling unescaped (it is trusted, template-built markup)
  while operator text in the same intro stays escaped. The subject is always text — no rich
  variables in subjects, so no HTML leaks into the Subject header.
- **Missing role names say "not set", missing emails are empty.** A `*_name` placeholder renders
  the literal "not set" when the resolver returns `None` (so a mail never reads "Hello , …"), but
  a `*_email` placeholder renders empty (an empty To/CC or a bare "mailto:" is worse than nothing).
  A `ROLE_NAME_PLACEHOLDERS` set drives this so the catalogue, preview and renderer agree.
- **Digest cadence = the policy repeat interval, tracked with a sentinel state.** A digest-enabled
  event sends one mail per recipient per interval; a `ReminderState` row with
  `reference_type="digest"` and `reference_id=0` records the cadence so `occurrence`,
  `next_due_at`, `max_repeats`, escalation and `repeat_while_pending_gt` apply unchanged without a
  second state model. Acting on every underlying item closes the sentinel for that event/recipient.
- **Rule specificity is by scope kind alone, lowest id breaks ties.** `privileged_only` >
  `access_profile` > `source` > `all`; within equal specificity the lowest id wins. No
  "most-recently-created" tiebreak: it is non-deterministic under concurrent creation and the
  brief pins lowest id.
- **A rule overrides the template and the policy, then adds recipients.** The winning rule's
  subject/intro (when set) win over both the policy-level default/subject and the template row;
  its `extra_recipients` are *added* to (never replace) the primary recipients and are deduped.
  A rule naming `administrator` (or an unresolvable role) falls back to the administrators exactly
  as the reminder escalation does.
- **The branding logo is an `<img>` the mail client fetches — the server never does.** `logo_url`
  validation is scheme/header-injection only (must be `http(s)` with no CR/LF); there is no
  server-side fetch, so this is not an SSRF surface. The signature is plain text, HTML-escaped at
  render, and no secret ever appears in the branding payload or its audit entry.
- **Version targeted at 1.1.0, reconcile at rejoin.** Phase J runs 0.11.0 → 1.0.0 in parallel
  against the same `main`; K was written at 1.1.0 and must be reconciled with the owner (and the
  migration chain re-based onto J's `0012_*` if it has merged) at rejoin.

Phase L (lifecycle events & bounded automation rules):

- **Lifecycle events are a defensive sync-end hook, never a sync dependency.** `run_sync` calls
  `capture_state()` before `apply_snapshot` and `derive_events()` after; both are wrapped so a
  derivation failure is logged and never fails the sync. Events are the *record* of a diff, not
  the diff itself.
- **Five event types from the sync diff.** `joiner` (no identity before, active-leaning after),
  `mover` (department / location / cost-centre / title changed on an existing identity),
  `leaver` (transitioned into a leaving state), `access_granted` / `access_removed` (entitlements
  added/removed). The leaver classification reuses Phase I `LEAVER_STATES` and
  `precedence.lifecycle_from_status` rather than a second, drift-prone state list.
- **Idempotency by unique `dedupe_key`, not by diff memory.** Each event carries a
  `dedupe_key` of `(sync_run, event_type, identity, …)` with a UNIQUE constraint, so re-deriving
  the same run inserts nothing; a re-sync with no state change produces no diff and therefore no
  events. The replayed `source_files` snapshot is the replay source.
- **Automation rules are bounded enums — no scripting, no expression language.** `event_type`,
  `condition` and `action` are all string enums; `condition_value` / `action_config` are
  validated JSON with a fixed key set per condition/action. A rule can only *notify*, *open a
  task* (`remove`/`grant`/`review`), *create an access request*, or *mark* a lifecycle-state /
  active flag — it cannot execute code.
- **`mark` applies the state change and then announces it.** A lifecycle-state change must not be
  silent: after setting `lifecycle_state` / `is_active` exactly as configured, `mark` sends the
  `lifecycle_event` notification to the manager and the identity. It never touches
  `manager_locked` / `account_type`.
- **`notify` recipients are the routing roles plus two the owner named.** The recipient list
  supports `manager`, `source_owner`, `technician` (the remediator), `reviewer` (the certification
  reviewer), `administrator` and `identity`; an unresolvable role falls back to administrators.
- **Seeded defaults are templates, and `clone` makes them tunable without code.** A fresh database
  seeds joiner → `task(review)`, mover → `task(review)`, leaver → `task(remove)` (all `always`,
  enabled, lowest id). `POST …/clone` copies a rule into an `enabled=false` draft with a
  `(copy)`-suffixed name, so the operator tunes + dry-runs a bespoke rule and leaves the template
  intact.
- **One winner per event: explicit condition > `always`, then lowest id.** `rule_for` scores a
  matching rule by condition specificity and breaks ties by id; there is exactly one winning rule
  per event, so actions never compose unexpectedly.
- **`automation_runs` is a fire-once ledger keyed on `event_id` (UNIQUE).** `evaluate_pending`
  scans events left-joined against it; an event with no matching rule is *skipped* (left
  unprocessed) so a rule added later still fires. One failing action is caught per-event and
  audited as `automation.rule_failed` without blocking the rest of the sweep.
- **`notify` reuses the Phase K `notify_event` path with `track=False`.** The automation
  notification is a one-off (no reminder state, no digest); it renders the `lifecycle_event`
  template/policy seeded by `ensure_seeded`, and its recipients are chosen per-rule from the role
  list above (defaulting to the event's manager).
- **The dry-run shares the exact matcher and action-description builder.** `POST …/dry-run`
  evaluates the draft rule against unprocessed events with the same `_condition_matches` /
  `rule_for` / `action_description` the engine uses, and writes nothing — the preview *is* what
  the engine would do.
- **The identity timeline merges two sources without a new table.** `GET
  /api/identities/{id}/timeline` unions the identity's lifecycle events and its audit entries into
  one chronologically ordered list, each tagged `kind=lifecycle_event|audit`.
- **Version targeted at 1.2.0.** Phases J→K→L are the 1.x line; L bumps both `pyproject.toml` and
  `package.json` to 1.2.0 and pins the migration onto `0013_k_email_rules` as `0014_l_lifecycle_automation`.

## Phase N (1.3.0) — time-bound access, approver delegation, bulk/scheduled requests

- **`starts_at` defers the grant, not the routing.** A request with a future `starts_at` still
  routes and collects approvals immediately; on full approval it enters `scheduled` (no grant
  task) and the leased `time_bound_access` job opens the grant task at `starts_at` — that is the
  "auto-grant at start". "Schedule a request to become active at a future date" is the same field:
  the *access becomes active* at the future date. A deferred-routing alternative (dormant request,
  no approval rows until `starts_at`) was rejected as a second lifecycle state machine with no
  distinct value.
- **`expires_at` auto-revokes via one `remove` task per held entitlement.** At `expires_at` the
  scheduler opens a `remove` remediation task per profile entitlement the recipient still holds
  (consistent with Phase L's per-entitlement `task(remove)`), then moves the request to a terminal
  `expired` status. The revoke tasks carry the normal verification state (pending → removed by the
  next sync). `expired` is terminal, so re-requesting after expiry is allowed; `scheduled` is
  "open" for the duplicate/cap rules.
- **Delegation is substitution, not parallel.** When an approval role resolves to an identity with
  an active delegation, the delegate receives the approval row in place of the delegator, recorded
  in `access_request_approvals.delegated_from_identity_id` (the delegate is `assignee_identity_id`).
  It is checked lazily at resolve time (`active = starts_at <= utcnow() < ends_at`, not cancelled),
  so no scheduler job is needed to expire one.
- **One active delegation per delegator; a new one supersedes.** Creating a new active delegation
  ends the current active one (`ended` + audited `delegation.superseded`), so resolution never has
  to pick between two. Past/ended delegations are immutable.
- **Delegation applies to approval routing only** (submit, preview, reassign), not to fulfilment
  (`open_grant_task`) or remediation/review routing — `resolve_request_route` takes an
  `honor_delegation=False` parameter, true only in approval contexts.
- **Bulk is non-atomic.** `POST /api/requests/bulk` runs each item inside its own savepoint
  (reusing `create_request`) and returns per-item `{created, failed}` results, so one bad item
  never rolls back the others and the caller sees exactly which items failed and why.
- **Time-bound sweep is a leased, single-owner scheduler job** (`time_bound_access` in
  `JOB_NAMES`/`JOBS`, gated by `SIA_SCHEDULER_JOBS`), mirroring Phase L's `automation_rules`.
  Auto-grant/auto-revoke open tasks — they never write to a source (no provisioning).

## Phase U (1.4.0)

- **Global search is one endpoint, grouped and RBAC-scoped.** `GET /api/search?q=&limit=` returns
  grouped results across all eight entity groups (identities, accounts, entitlements, sources,
  access profiles, campaigns, catalog roles, requests); each item carries `type`/`label`/`href`
  so the UI renders it directly. Scope matches the corresponding list endpoint (admin = all,
  auditor = read, manager = own team, end user = own access), so search never leaks more than a
  list page would. `Cmd/Ctrl+K` focuses it.
- **Saved views are per-user list state.** A `saved_views` table (`user_id`, `page`, `name`,
  `filters` JSON, `columns` JSON, `sort` JSON, `is_default`; unique `(user_id, page, name)`)
  round-trips the filter/column/sort state on the core list pages (Identities, Accounts,
  Entitlements, Access Requests, Sync Runs, Audit). Owner-scoped: a user edits their own; admin
  reads all for support.
- **Bulk actions are a minimal, safe set.** Checkbox selection + a bulk bar on `DataTable`; v1
  actions are identity enable/disable, access-request cancel, entitlement CSV export. Each bulk
  write is one audit entry with a per-item `{done, failed}` result (Phase N's non-atomic bulk
  shape), never a source write-back.
- **Keyboard shortcuts are frontend-only and always-on.** `Cmd/Ctrl+K` and `/` focus search;
  `g d/i/s/c/a` navigate (Dashboard / Identities / Sources / Campaigns / Audit); `?` opens a
  shortcuts overlay. A settings toggle persists "enabled" (default on). No command palette in v1.
- **Accessibility bar is WCAG 2.1 AA**, enforced by axe-core in the gate across every route in
  light and dark at 360 and 1440 (Phase W's pattern): fix serious/critical and AA
  contrast/focus/label violations, add focus-visible indicators, form `htmlFor`, dialog focus
  traps and `aria-labelledby`, a skip link, and `scrollable-region-focusable` on overflow tables.
- **i18n is UI chrome only, English first.** `i18next` + `react-i18next`; every frontend UI string
  is extracted to locale files (`en` default) with a language switcher persisted per user. Seeded
  data, catalog descriptions, audit detail payloads and backend error strings stay English (data,
  not UI — the UI maps error *codes* to localized text). Date/number formatting via `Intl` with
  the selected locale.
- **Time zones are per-user with a global default.** `users.timezone` (nullable IANA name) plus a
  `ui_settings` singleton `default_timezone` (default `UTC`); the DB keeps storing UTC. A shared
  `formatDateTime(value, { timeZone })` util replaces every raw `.toLocaleString()` so all
  timestamps (audit, sync runs, requests, notifications, campaign due dates) render in the user's
  zone with the correct offset.
- **100k-identity scale target is Postgres.** Convert any still-client-paginated hot list to
  server-side pagination and index the hot paths (list filters, search columns, dashboard KPIs,
  correlation lookups). A committed seed generator + load harness prove p95 latencies under target
  (list < 200 ms, search < 300 ms, dashboard < 500 ms) at 100k identities. SQLite stays "correct,
  not tuned for 100k".

## Phase O2 — Delta aggregation (Entra + LDAP directory connectors)

- **Delta state lives in a dedicated `source_delta_states` table, never in
  `connector_config`.** `connector_config` is admin-owned and edit-compared for change
  detection; the delta link / watermark / cookie is connector-written on every successful run and
  reset on config changes. Putting the two in one document would conflate "what the admin asked
  for" with "what the connector saw last", and the edit-diff that invalidates the state would also
  clobber the admin's own fields.
- **Entra delta is the Microsoft Graph `/delta` query.** First run (no stored `@odata.deltaLink`)
  is a full snapshot and captures the link; later runs send the link and receive only
  changed/added/removed objects. `{"@removed": ..., "id": ...}` tombstones are mapped to the
  deletion guard (the account is flagged `is_active=false`), never a silent hard delete. An
  expired link / `resyncRequired` (410) falls back to a full read and captures a fresh link.
- **LDAP delta is DirSync when the server advertises it, else a high-water filter.** AD's DirSync
  control (OID `1.2.840.113556.1.4.841`) returns only changed objects with an opaque cookie; the
  generic fallback filters on `modifyTimestamp >= watermark` (or `uSNChanged >= watermark` on AD)
  over the existing ldap3 connection. A cheap full read of *ids only* always runs so the previous
  run's account set can be diffed for removals — the generic filter cannot report a deletion.
- **The LDAP filter uses `>=`, not `>`.** With one-second `modifyTimestamp` granularity a strict
  `>` could miss an entry modified in the same second as the watermark; `>=` re-fetches the entry
  that *set* the watermark (idempotent, harmless) rather than risk a missed change.
- **The watermark is the highest timestamp seen, taken from the id-only read.** It advances even
  on a delta run, because the id read is always the full directory. `uSNChanged` wins over
  `modifyTimestamp` when both are present (AD has a monotonic integer; the generic directory may
  not populate either, in which case delta is a no-op full read).
- **Editing `connector_config` or the secret invalidates the stored state.** `PUT /api/sources/{id}`
  compares the incoming config against the stored one and clears the delta row when the fields that
  shape what the directory returns change (base DN / filter / page size / credential), so the next
  run is a full snapshot instead of a stale delta. The explicit `POST /api/sources/{id}/delta/reset`
  is the operator-facing "force full sync".
- **The apply path is not forked.** The connector produces the same `SnapshotFetch` shape; a true
  delta run rebuilds the full account list from the stored accounts minus the removals, overlaid
  with the changed subset, and `apply_snapshot` is unchanged. `records_fetched` /
  `records_changed` / `delta` / `full` ride in the run stats and the run log so a delta run is
  visibly smaller.
- **Migration `0017_o2_delta` chains onto the U-phase head.** It was written phase-scoped
  (`0012_o2_delta`, `down_revision = "0011_sod_risk"`) so it would not collide with the parallel
  Phase J / Phase K `0012` while O2 was parked on its own branch. At the rejoin it is renumbered
  `0017_o2_delta` with `down_revision = "0016_u_ux_i18n_scale"`, keeping the chain linear.
- **A business role may bundle access profiles from any source** (a single access profile is
  pinned to one source). Membership is **attribute rule ∪ manual members**, computed on read and
  never cached, so a sync that changes an identity's attributes is reflected immediately. The
  rule wins over a manual assignment when both apply.
- **The membership rule resolves attributes, then first-class columns.** Each condition reads
  `identity.attributes[key]` first and falls back to `department` / `title` / `location` /
  `lifecycle_state` / `email` / `username` / `display_name`, so a rule can match both synced
  attributes and columns the app already maintains.
- **Birthright auto-approves only non-privileged bundles; privileged ones route normally.** A
  request whose bundled profiles are all non-privileged (catalog inheritance included) is created
  directly `approved` with an open grant task and no approval rows; otherwise it flows through
  the normal manager / source-owner / technician / administrator route with the role as
  justification. Rule *changes* do not sweep birthright automatically — the explicit
  `POST …/birthright/generate` is the bulk trigger (`shortcut:` deferred to a policy hook on sync).
- **A certification "remove" is bookkeeping, not provisioning.** It drops a **manual** membership
  when one exists and records the decision for rule-based members, leaving the rule authoritative.
  This keeps the no-write-back guarantee: removing access still produces a remediation task, never
  a directory write.
- **Co-occurrence suggestions are descriptive only.** Pairs of access profiles with ≥ 2 shared
  holders are ranked and returned as read-only suggested bundles; nothing is created or changed
  until an operator acts on a suggestion.

## Phase P (1.7.0) — multi-stage certifications, who-has-this-access, evidence, sign-offs

- **Multi-stage is opt-in per campaign and the legacy shape is preserved byte-for-byte.** Stage
  rows only exist when the creator adds stages (create-time `stages: [manager,
  entitlement_owner, source_owner]`, validated: known kinds, no duplicates, ≤ 5). A campaign
  without stage rows serialises `stages: []` / `stage_progress: []` / `stage_decisions: []`
  exactly as 1.6.0 did; the existing test suite passed unmodified.
- **A revoke at any stage wins immediately and fires the existing revocation path.** The stage
  engine mirrors the final state onto the item columns (decision / comment / decided_at /
  decided_by) and calls the pre-existing remediation machinery — there is no second revocation
  path. An approve only lands on the item when the last stage clears (or every later stage skips
  for lack of a reviewer).
- **An unresolvable stage reviewer skips audited and falls through** (chained skips allowed) so
  an item is never stuck behind a manager slot nobody filled. The skip is recorded
  `skipped` / `stage_skipped: no_reviewer` with the same audit action a manual skip uses.
- **The per-stage queue rides the existing list endpoint**: `GET /api/campaigns/{id}/items?stage=mine`
  (the brief's contract) returns the items whose *current* stage resolves to the viewer;
  admins see every pending item. For a legacy campaign (or a viewer the engine cannot
  attribute) the filter answers the plain list rather than an empty set, so an old client URL
  keeps working.
- **The UI surfaces stage progress without forking the page**: a `stage_progress` timeline strip
  renders only when the campaign is multi-stage, the Review queue gains a "My stage queue" filter
  for those campaigns, and the Items table shows an `S1:approved · S2:pending` trail under the
  decision badge. Legacy campaigns render exactly as before.
- **Who-has-this-access is one read-only answer per object** (exactly one of `entitlement_id` /
  `access_profile_id` / `business_role_id`, else 422; admin + auditor only, enforced by
  `ReadUser` + role check in the UI). The panel reuses the per-object routes the UI already
  linked to and aggregates direct / profile / role channels with the account, profile or
  request that brings the access.
- **Evidence metadata in DB, bytes on disk under `SIA_MEDIA_DIR`, sha256 in the audit entry.**
  No BLOBs. Uploads are whitelisted (png/jpeg/webp/mp4/webm/wav/mpeg/mp4-audio — 415 otherwise),
  capped per file and in total (413, audited as `evidence.quota_exceeded`), and every download
  is itself audited with the hash so an auditor can prove who took a copy of what. Writers are
  admin / campaign reviewer / item assignee; deletes are admin-only.
- **The sign-off pins the summary's sha256, not a mutable snapshot.** `POST /signoffs` renders
  the deterministic reportlab PDF at sign time, stores its sha256 with the statement, and the
  endpoint returns the campaign so the UI can refresh. Only an administrator or the campaign
  reviewer may sign (403 otherwise). The signed PDF is re-downloadable at
  `/summary.pdf` for the compliance package.
- **Entitlement ownership is a hand-set governance attribute, never a sync casualty.**
  `owner_identity_id` (null clears) is writable via `PUT /api/entitlements/{id}` and
  `owner_locked` marks a source-managed owner that syncs may not overwrite. The entitlement
  owner stage falls back to the source owner when the entitlement has no owner.
- **The evidence download route keeps `CurrentUser`** (the brief's admin/auditor wording was
  relaxed during implementation: the campaign reviewer and item assignees need their own
  uploads, and every download is audited by hash — permission tightening can ride a later
  policy hook without breaking the UI).

## Phase Q (1.8.0) — integrations: webhooks, API keys, syslog, ITSM sync, ingestion, config transfer, launch links

- **Webhook emission is one additive tail hook in `append_audit`, inside the caller's
  transaction.** Phase P had just rewritten the chain, so Q touches it in exactly one place,
  after the entry is flushed and the sequence synced: matching enabled webhooks get a
  `webhook_events` outbox row in the same transaction, and the hook swallows every exception —
  it must never roll back a claimed audit entry or alter a hash. A rolled-back write therefore
  never emits, and `verify_chain` stays green (a test fires emissions through the hook and
  re-verifies the chain).
- **The outbox pattern runs three times, for the same reason each time.** Webhooks
  (`webhook_events`), ITSM (`itsm_sync_queue`) and the syslog cursor are all claim-advance /
  deliver-later: the caller's write never waits on a network, a failed delivery leaves the row
  (or cursor) in place for the next scheduler tick, and CAS claims make double-delivery
  impossible under concurrent pumps. Backoff is 1/5/15/60/240 minutes, exhausted after 12
  webhook attempts.
- **API keys are machine principals, not a parallel auth system.** A key mints a real users row
  (`svc-…`, password hash `!` that never verifies) with a normal role, so RBAC, `require_roles`,
  audit attribution and admin tooling all apply unchanged; `get_current_user` gained only an
  additive fallback (cookie first, then `Authorization: Bearer sia_…` / `X-API-Key`). Secrets
  are stored sha-256 with a display prefix, are returned exactly once, and support expiry and
  revocation (revocation also deactivates the machine user).
- **Syslog export walks the immutable audit ids and never mutates the chain.** A
  `integration_state` cursor ships RFC 5424 lines with the entry's hash/prev_hash in a
  `sia@48596` structured-data element so a SIEM can verify chain continuity off-box. A failed
  batch keeps the cursor (UDP is fire-and-forget by protocol; TCP failures surface through the
  state row) and retries next tick.
- **ITSM status pull is visibility only, by decision.** The pump writes ServiceNow/Jira state
  onto `external_status`, but nothing a remote system says ever decides a SIA task — close and
  cancel stay technician actions. Push rows are enqueued in the *transition's* transaction, so
  a rolled-back decision never opens a ticket, mirroring the webhook rollback guarantee.
- **Config export carries no secrets by construction** (secret columns are simply not read) and
  import is keyed by natural keys with `overwrite=false` create-missing semantics; `dry_run`
  (the default) runs every section inside a `begin_nested()` savepoint — a full `db.rollback()`
  would expire the caller's objects (the Phase G MissingGreenlet gotcha) — then rolls back only
  the savepoint.
- **Ingestion normalizes vendor logs at the boundary and dedupes in the database.** Each
  connector maps its vendor payload to one shape (`occurred_at/external_id/actor/action/…`) and
  `ingested_events` carries a unique (connector, external_id) constraint, so replay is idempotent
  even across process restarts. A fresh connector's first empty pull establishes the cursor at
  now minus a 15-minute lookback instead of ingesting the vendor's whole history.
- **SAML stays out of scope** (the unit says "No SAML"): SSO identity-provider federation
  remains the Entra OIDC work from earlier phases; Q adds no new SSO machinery.
