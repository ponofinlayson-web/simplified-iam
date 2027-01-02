# AGENTS.md — working rules for agents building Simplified-IAM

You are building **Simplified-IAM**: a stand-alone, open-source, self-hosted identity governance
& administration web app (clean-room alternative to SailPoint IdentityNow). Read `docs/SPEC.md`
first — it is the contract. `docs/research/sailpoint-identitynow-research.md` explains the domain
and why the spec says what it says.

> **Working with other agents** (goose / OpenHands): the shared work board, phase dispatch and
> machine topology live in `AGENTS-internal.md` (local-only, not committed). Contributors can ignore it.

## Non-negotiables

1. **Stand-alone.** No dependency on any other project in this repository. All code lives in this
   repository. Never import from or modify sibling directories.
2. **Spec is law.** Build what `docs/SPEC.md` and the current phase brief say. If something is
   genuinely impossible, implement the closest safe alternative and note it in the phase summary.
3. **Verification before claims.** Run the commands below and paste real output. Never claim a
   test passes without running it. Never fabricate counts, SHAs, or screenshots. UI changes are
   additionally proven **in a real browser against a running build** (Playwright drive of the
   actual flow) before commit — and always before push; build-green alone is not verification.
4. **Working tree hygiene.** Commit in logical chunks with clear messages. Before finishing a
   phase: `git status` clean, tests green, build green, CHANGELOG updated.
5. **Security defaults.** Secrets write-only; session cookies httpOnly; RBAC on every route;
   audit on every write; SSRF guard on user-supplied URLs.

## Commands (verified with node 24, npm 12, uv 0.13, python 3.13)

```bash
# backend (Python 3.12 via uv)
cd backend && uv sync && uv run pytest        # NOTE: addopts is already -q; do NOT add -q again
uv run uvicorn app.main:app --reload --port 8095     # dev API

# frontend (React 18 + TS + Vite + Tailwind)
cd frontend && npm install && npm run build          # gate: tsc -b && vite build
npm run dev                                          # vite on 5173, proxy /api -> 8095

# full stack
docker compose up -d --build                         # app on http://localhost:8095
./scripts/smoke.sh                                   # 20-check e2e vs a running instance
python3 scripts/acceptance_evidence.py               # deletion guard / correlation / tamper

# lint
cd backend && uv run ruff check . ../scripts && uv run ruff format --check . ../scripts
```

Backend venv is `backend/.venv` (create with `uv sync`). The frontend dev server proxies `/api`
to `http://localhost:8095`. Production image builds the SPA and serves it from FastAPI.

Gotchas learned in Phase A:
- `pyproject.toml` sets `addopts = "-q"`, so `uv run pytest -q` becomes `-qq` and the
  "N passed" summary line is hidden. Run `uv run pytest` to see the count.
- Docker in this container needs `sudo -n docker ...` (the default user has no socket access).
- Compose container names follow `<project>-<service>` (`simplified-iam-app`); the data volume is
  `simplified-iam_sia-data`. `docker compose down -v` resets to a true first boot.
- Scripts take credentials from `SIA_SMOKE_USERNAME` / `SIA_SMOKE_PASSWORD` (default `admin/admin`).
  A fresh dev volume bootstraps `admin`/`admin` with a forced password change.
- pydantic-settings: an explicit `Field(alias=...)` bypasses `env_prefix`. Use
  `validation_alias="SIA_X"` when both are needed, otherwise `SIA_X` is silently ignored.

Gotchas learned in Phase B:
- ldap3 connections must be opened with `lazy=False`. A lazy connection defers the bind to the
  first operation, so a wrong service password is never checked and PTA accepts anything.
- ldap3 `Tls(ca_certs_data=...)` must be a **str** PEM; bytes fail inside `ssl` with
  "cadata does not contain a certificate". A value without `-----BEGIN` is treated as a path.
- `PUT /api/settings` mutates the process-global cached `Settings`; a test that raises
  `max_login_attempts` leaks into later tests. Read the limit from `get_settings()` in tests
  instead of hard-coding 5.
- glauth has no StartTLS and a distroless image, so the demo proves LDAPS (cert generated on the
  host by `deploy/glauth/generate-demo-cert.sh`). glauth entries are `posixAccount`, so the
  connector needs `filter=(objectClass=posixAccount)` and `account_attr=uid` — the AD and
  `person` defaults match nothing.
- `GET /api/accounts` returns a bare list (Phase A shape) and ignores `source_id`; filter client-side.
- The demo directory is an optional compose profile: `docker compose --profile directory up -d`.
  Run `python3 scripts/live_ldap_smoke.py` (or `.sh`) for the 18-check LDAP/LDAPS/PTA evidence.

Gotchas learned in Phase C:
- Auth is **cookie-based** (httpOnly session cookie), not bearer tokens: `curl -c/-b cookiejar`.
  `POST /api/auth/login` returns the user, not a JWT. Source test/sync are per-id
  (`POST /api/sources/{id}/test`); `/api/sources/validate-config` only validates.
- The Entra authority is the `/v2.0` metadata base (`/{tenant}/v2.0`), but the oauth2 endpoints
  are one segment shorter: `/{tenant}/oauth2/v2.0/{authorize,token}` and
  `/{tenant}/discovery/v2.0/keys`. `EntraConfig._tenant_base()` / `entra_oidc._tenant_base()`
  drop the `/v2.0` suffix. The first cut nested them as `/{tenant}/v2.0/oauth2/v2.0/authorize`,
  which real Entra 404s on (the mock matched the bug, so smokes passed); fixed 2026-12-31.
- Entra **directory roles are double-counted** unless deduped. `GET /users/{id}/memberOf` returns
  directory roles and admin units *alongside* groups, and `_fetch_directory_roles`
  (`transitiveMemberOf/microsoft.graph.directoryRole`) returns them again, so `_assemble_snapshot`
  appended each role name twice and `apply_snapshot` hit `UNIQUE(account_entitlements.account_id,
  entitlement_id)`. Fix: `record.entitlements = list(dict.fromkeys(...))` in `_assemble_snapshot`
  (root cause) plus `for name in dict.fromkeys(record.entitlements)` in `apply_snapshot` (defensive
  boundary). Only a **real** tenant reproduces it — the mock has no directory roles in `memberOf`.
  Fixed 2026-12-31 (env-24).
- `docker compose exec app python` is not the app interpreter (no pydantic); use
  `/app/.venv/bin/python` with `PYTHONPATH=/app`. To prove a production-default behaviour in the
  running demo, `exec -e SIA_ALLOW_PRIVATE_URLS=false app ...` overrides the overlay value.
- SSRF guard (`app/core/net.py`): `ipaddress` reports CGNAT `100.64.0.0/10` as **not** private, so
  it needs its own check; TEST-NET ranges (`203.0.113.x`, `198.51.100.x`, `192.0.2.x`) are *also*
  `is_private`, so fixtures must use a real public address (`8.8.8.8`). Tests patch
  `net._resolve_all` (autouse in conftest) — never the guard — to stay network-free.
- pydantic-settings with `extra="ignore"` silently drops an env var that has no `Settings` field.
  `SIA_ENTRA_OIDC_ENABLED` was documented and set by compose but ignored until it became a real
  field. A field and a `@property` cannot share a name (`entra_oidc_configured` is the property).
- The wizard's `validateStep` applies the file-column `native_id` check to every type except LDAP;
  add `!isEntra` (and any future non-column type) or step 2 blocks with "Map a column to Native ID".
- When a commit references a new `MappedRecord` field, commit the dataclass change in the same
  commit — `a0f5394` set `first_name`/`entitlement_types` without them, leaving HEAD broken.

Gotchas learned in Phase D:
- `uv run pytest` from `backend/` picks up `../scripts` only for ruff, not pytest. The scripts
  dir has no tests; `ruff check . ../scripts` is the lint gate.
- The wizard's `validateStep` applies per-step rules: step 1 = connection (URL, auth fields),
  step 2 = schema (record path, `native_id`, entitlement field). Running schema checks on step 1
  leaves **Continue** permanently disabled — the exact bug that shipped in the first cut.
- `SecretInput`/`Input` in `components/ui/Input.tsx` render a bare `<label>` with no `htmlFor`, so
  Playwright's `get_by_label()` does not resolve. Target `label:has-text(...)` then
  `xpath=following-sibling::*[1]` and the `input` inside it.
- The demo API's limit-offset mode reads `per_page`/`page` (page units), cursor mode reads
  `paging=cursor` + `limit`/`cursor`. Configuring the default `limit`/`offset` against it returns
  one short page of 20 < `page_size` and the spec-mandated short-page stop fires — the sync ends
  with 20 of 45 accounts. This is correct behaviour, not a bug: use `per_page`/`page` with
  `offset_unit=pages`, or check the preview row count before saving.
- `frontend/package-lock.json` is at `0.1.0` and does not track the package version; `npm ci`
  does not care, and the version test only pins `pyproject.toml` + `package.json`. Don't "fix"
  it as part of a version bump.
- A short final page is normal for `limit_offset` (45 users / 20 per page → last page has 5).
  Any "truncation warning" built on the short-page stop would fire on nearly every real sync.
  Truncation is surfaced by the **Test configuration** preview row count, not by a sync warning.

Gotchas learned in Phase F:
- `Badge` / `PrivilegedExplained` did not forward `data-testid`; the component now takes a
  `testId` prop. A Playwright `wait_for_selector` on a badge that silently drops the attribute
  times out with no clue — check the component before blaming the data.
- `useAsync` has an `enabled` option; a drawer that is closed must pass `{enabled: id !== null}`
  or it requests `/api/catalog/roles/null` (422) on every page that renders it.
- The campaign **Items** tab is client-paginated (25/page); a walkthrough must click "Next page"
  until the target row appears, and `DataTable`'s pager buttons are `aria-label="Next page"`.
- The Entra and catalog smokes recreate sources/identities. An **active** campaign is never
  regenerated automatically, so its items can lose the seeded (identity, entitlement) pair.
  `POST /api/campaigns/{id}/generate` is idempotent (keeps decided rows) and is allowed on an
  active campaign — call it from the walkthrough seed when the item is missing.
- `/api/sources` list rows have no `connector_type`; read `/api/sources/{id}` if you need it.
- `GET /api/catalog/rules` returns the shipped rule document (`schema_version, description,
  source_url, scope_namespace, include, exclude`) — not a `rules[]` list. Payload key sets are
  pinned in `test_catalog_api.py`; update both when the shape changes.
- Walkthrough scripts lint with the backend gate (`ruff check ../scripts`): long string literals
  in assertions are E501; split them rather than adding `noqa`.

Gotchas learned in Phase G:
- SQLAlchemy column defaults are **not** applied to a transient (never-inserted) object, so the
  env-mode settings row serialised `timeout_seconds = None` and `GET /api/email/settings` 500'd.
  `_env_settings()` sets every defaulted field explicitly; a payload-key-set test pins both modes.
- pydantic `EmailStr` rejects `user@localhost` ("the part after the @-sign should have a period").
  Self-hosted relays and Mailpit need those addresses, so `schemas/email.py` accepts a dotless
  ASCII domain as a special case and runs the full `pydantic.networks.validate_email` otherwise.
- Compose `ports: - "8025"` (no host side) **publishes a random high host port**. To keep a
  service compose-network-only, use `expose:` — check with `docker port <container>` (must be
  empty).
- A save button that closes the modal makes the next Playwright click race a detached element.
  Wait, then re-open the modal before asserting on a footer action.
- A `Select` is not a checkbox: Playwright's `check()` throws "Not a checkbox or radio button".
  Use `select_option(value)` for `dev_sink` and the auth/security fields.
- `must_change_password` does **not** block API access (the login dependency ignores it); a 401
  on a later call means the login itself failed. Check the password before suspecting the flag.
- Rows in the email delivery log open their drawer through the **View** button, not a row click.
- The **scheduler pumps the outbox every 30 s** (`scheduler_tick` → `pump_with_lock`), so it can
  claim a queued message before a test's own `POST /api/email/pump`. The row is delivered exactly
  once (CAS claim), but a single immediate read of Mailpit can miss it while the scheduler's SMTP
  transaction is in flight — poll for the message instead of asserting on the first read.
- `DELETE /api/users/{id}` takes a **numeric id**; a username returns 422. Read the id from the
  list response before cleaning a seeded user up.
- From the host-verification fixes (`c98465b`, `cade341`): SQLAlchemy's "one obvious" way to
  tolerate a unique violation — `db.rollback()` — destroys the **caller's** uncommitted work and
  leaves ORM attributes expired (the next access raises `MissingGreenlet`). Tolerate a collision
  with a scalar pre-check **plus** `begin_nested()` (a savepoint): `await db.rollback()` inside
  the nested block rolls back to the savepoint only. Any `db.rollback()` in a shared session must
  own that transaction.
- SQLite reuses a table's numeric id after `DELETE` (no AUTOINCREMENT by default). A dedupe key
  built from a numeric id outlives the row it described: campaign 1 deleted → new campaign 1 →
  its launch mail is suppressed by the old key. Key on the instance (`created_at`), not the id,
  and when counting rows for an entity, filter on the instance too.
- A queue claim of `limit=1` picks the **oldest** due row. If an older pending row exists (the
  launch mail of a deleted campaign), `POST /api/email/test-message` delivered that one and
  reported the operator's own message as failed. A caller that needs a *specific* row delivered
  now must restrict the claim (`pump(only_id=...)`).
- A smoke that ignores a response status can pass while the request 500'd. `live_email_smoke.py`
  used to call `/start` blind and then count rows by `reference_id` alone — the stale row for the
  reused id 1 satisfied the check. Assert the transition, and match on instance + unique name.
- `scripts/smoke.sh` deletes its source and users on the way out; identities survive **without
  entitlements**, so `/campaigns/estimate` returns 0 and `/start` answers 409 ("Generate review
  items before starting"). A later smoke needing a campaign must seed its own reviewable data
  (ask the estimator — the identities list has no entitlement count, only `account_count`).
- The production image contains no `scripts/`. To run a smoke inside the app container (so the
  compose hostname `mailpit` resolves), `docker cp` it to `/tmp` first; `/app/scripts/...` does
  not exist. Only the `demo-api` / `mock-scim` / `mock-google` overlays set
  `SIA_ALLOW_PRIVATE_URLS=true`; without one of them the Web API smoke fails with "must use https".
- A plain `docker compose up -d --build app` recreates the app **without** every overlay, so
  `SIA_SMTP_ENABLED` goes back to `false` and the governance/email smokes fail only on the
  "mail is in Mailpit" checks (everything else is green). Recreate with the overlays the smoke
  documents — `docker compose -f docker-compose.yml -f compose.mailpit.yml up -d app` — before
  suspecting a regression; the data volume survives the recreate.
- With the `mailpit` overlay up the app boots in **env mode** (`source=env`), so the email modal
  is read-only and `email-save` / the selects are `disabled`. A walkthrough that edits the modal
  must first save a DB row (`PUT /api/email/settings`, as `phase_g_screenshots.seed()` does) —
  a Playwright `select_option` on the disabled select just times out with no clue.
- Neither the page nor the modal body scrolls the **window**: the page `<main>` is the scroller
  (top bar 64 px), and the modal body is a `max-h-[70vh] overflow-y-auto` div above a fixed footer.
  `scroll_into_view_if_needed()` does nothing when the *control* is visible but its card's bottom
  is not; scroll the card/panel itself to the top of its nearest scrollable ancestor and assert
  the bounding box before a screenshot. Toasts live bottom-right for 4.5 s and overlap an open
  drawer — wait for `[role=status]` to leave the DOM before shooting.
- A `<select>` cannot be captured open, and a native select's option label is clipped with no
  ellipsis once it exceeds the box minus ~36 px (arrow + padding). Measure each option with a
  canvas `measureText` in the select's computed font (`responsive_check.py`), and keep the labels
  short with the explanation in the field hint.

Gotchas learned in Phase H:
- `GET /api/reviews/queue?campaign_id=` filtered the rows but not `total` (two queries built
  separately; the count one missed the filter). Any list with a filter must assert on `total`
  with **two** matching parents in the fixture, or the test cannot see it.
- `scripts/smoke.py` links its reviewer to `identities[0]` (Alice, no manager) and scopes the
  campaign to all sources, so Phase H locks the reviewer's own items. The smoke must scope the
  queue with `campaign_id` (stale active campaigns of earlier failed runs share that identity),
  assert the lock + 403, approve the rest, and have **admin** decide the locked ones before the
  completion check. A failed smoke leaves its active campaign behind — delete it by name.
- `RoutingIdentity` has `display_name`, not `name`; a picker reading `row.name` renders blank
  options with no error. `identityLabel(row)` in `governance/RoutingCard.tsx` is the one helper.
- Playwright is not in the system python; the venv is `/tmp/pw` (`/tmp/pw/bin/python
  scripts/phase_h_screenshots.py`). `/tmp` may not survive a container restart — recreate it with
  `pip install playwright && playwright install chromium` if missing.
- `detected` (sync proved the removal) is a terminal task state: it cannot be cancelled or marked
  done through the API, but it **counts** toward `max_open_per_identity` (`OPEN_STATUSES`).


Gotchas learned in the 0.8.1 host-verification fixes:
- Rebuilding with `docker compose up -d --build app` **without the overlay files** silently drops
  every overlay env var (`SIA_SMTP_ENABLED`, `SIA_ALLOW_PRIVATE_URLS`, …): the app boots with
  email disabled and the governance smoke fails its two Mailpit checks with no code change.
  Always pass the full `-f` set the stack was started with (check `docker compose ls`).
- `live_governance_smoke.py` / `live_email_smoke.py` resolve `mailpit` by compose hostname: run
  them from the host and the first Mailpit call dies with `Name or service not known`. `docker cp`
  to `/tmp` and `exec` with the app interpreter (`/app/.venv/bin/python`).
- `live_ldap_smoke.py` only **updates** an identity profile that already exists for the directory
  source (`PUT /api/identity-profiles/{id}`); a fresh volume has none, so the synced accounts sit
  without a profile and every identity column stays `None`. Create one (`POST`, `auth_mode=ldap`)
  before expecting attributes on the LDAP identities.
- A "looks like a list repr" repair must anchor on the whole value (`startswith('[')` **and**
  `endswith(']')`); a bare `"%['%"` LIKE also catches `o['brien@corp.example.com`. And when the
  recompute can't reach a row, unwrap the repr (`ast.literal_eval`, first element) instead of
  clearing the column — the real value was inside it all along.

Gotchas learned in Phase F2:
- `GET /api/catalog/roles` list rows carry no `key` (the Phase F shape); find a role by `name`
  within `?vendor=…&origin=custom`, or read `/api/catalog/roles/{id}`.
- The vendor-toggle confirmation reads `Enable {Vendor} · {product}?` where **product** is the
  data file's `product` ("Groups and projects" for GitLab, not "GitLab"). Assert against the
  product, not the vendor name.
- `Toggle` (`components/ui/Input.tsx`) has no `data-testid` passthrough; its label is an
  `sr-only` span, so Playwright reaches it with `get_by_role("switch", name="Privileged")`.
- A Playwright run always sees one `401 /api/auth/me` before login; allow-list that path when
  failing on API responses, like `phase_g_screenshots.py` does.
- `POST /api/catalog/links` is idempotent for an existing (entitlement, role) pair (200, the
  same link), but 400 `CatalogRoleInactiveError` for a role of a disabled vendor — the role is
  visible, just dormant.
- Disabling a vendor hides the dormant links from the entitlement's `catalog` summary but keeps
  the link rows: `dormant_links` in the audit entry counts **pending pattern suggestions** too,
  so a smoke's expected count includes them.
- The admin guide, SPEC and README had Phase F numbers (five vendors / 215 roles / the old
  catalog version); an F2 doc pass must update the vendor set everywhere, not only add sections.
- `docker compose up -d --build app` rebuilds the image but does **not** recreate a container
  whose config did not change, so a healthy app keeps serving the previous bundle (the image
  timestamp moves, the container's does not). After a frontend-only change run
  `up -d --force-recreate --no-build app` and compare `ls /app/frontend/dist/assets/*.js`.
- `GET /api/overrides` sorts pending rows **last** and `limit` is capped (200 for campaigns,
  500 for overrides). A seed that looks for "my request is already pending" on the first page
  misses them; query `status=pending` with the cap. A stale pending request for a deleted
  campaign (SQLite reuses its id) is identified by comparing the request's `created_at` with
  the campaign's — the instance, not the id.
- `scroll_modal_to(panel)` leaves the panel's last rows under the footer when the panel is
  taller than the body; the screenshot MUST ("the last one whole") needs
  `scroll_modal_by(last_row, "bottom")` plus `assert_fully_inside(row, MODAL_BODY)`.

Gotchas learned in Phase H run 2 (0.9.0, access requests):
- Routing settings are **persistent and shared**: `PUT /api/settings/routing` is a full replace
  whose keys are `default_approval_route` / `default_fulfilment_route` / `default_revoke_route`
  (not `approval_route` …). A walkthrough seed that saves `[manager, source_owner, administrator]`
  makes a later smoke's hard-coded "default route == [manager, source_owner]" fail with a correct
  route. A smoke must **pin** the defaults it asserts on and restore the snapshot in its footer
  (`live_requests_smoke.py` does).
- The reviewer role is the **requester persona**: `/api/identities` and `/api/access-profiles`
  accept `CurrentUser` and scope reviewers to own identity + reports / active requestable profiles.
  Without that the request modal and My Access 403 for the very role that needs them.
- Overrides for a locked approval row are `reference_type="access_request_approval"` with the
  **approval row id** (not `access_request` + request id — that type does not exist). The admin
  table links through `OverrideOut.access_request_id`, resolved via the approval row.
- A recipient never grants their own access: when the **technician is the recipient** the grant
  task falls to an unassigned administrator row. A screenshot seed that wants a technician's grant
  task page must have a **third party** request (Bob → Engineering, Frank technician), not the
  technician requesting for himself.
- `GET /api/notifications` is 404/401-bait; the inbox is `GET /api/notifications/inbox`
  (`unread_only`, `limit` 1–200, `offset`) + `/unread-count`. The bell panel renders **before**
  its inbox request resolves — `wait_for_selector('[data-testid^="notification-item-"]')`, not
  `items.count()`.
- Playwright's browser cache under `~/.cache/ms-playwright` can go stale after a container
  restart while the `/tmp/pw` venv survives: the banner "Please run playwright install" is
  printed mid-run and every `wait_for_selector` times out. `playwright install chromium` first.
- A walkthrough that logs in several users in **one page** sees one console `401` per
  `login()` (the shell polls `/api/auth/me` before the cookie exists). Allow-list `"401"` in the
  console collector like the API collector does for `("/401", "/api/auth/me")`.
- The seed must be **state-normalising**, not only idempotent: the walkthrough *approves* the
  override at step 106, so the next run's Alice→Diego request is no longer `pending_override` —
  cancel it and submit a fresh one. And never iterate a **stale submit payload** after acting on
  the re-read detail (`already approved` 409 from the dead second loop).
- `live_requests_smoke.py` takes ~4 min (two real one-minute reminder waits); run it inside the
  app container (`docker cp` + `/app/.venv/bin/python`) so `mailpit` resolves. Run long gates
  (`uv run pytest`, the walkthrough) with `nohup … > /tmp/x.log &` and poll the log — a
  foreground step that outlives the watchdog loses its turn.
- `PUT /api/sources/{id}` reads `model_dump(exclude_unset=True)`, so it can tell "not sent" from
  "sent as null" — but its field loop skipped every `None`. The UI's **None** option for
  Owner / Technician (`IdentitySelect`, `value=""` → `null`) therefore saved and toasted while
  keeping the old person, and no test noticed because the fixture also had no default
  technician (the fallback fired anyway). When a route case needs "nobody", read the field back
  after the PUT, or set the default technician too.
- The approval row carries flat reassignment fields (`reassigned`, `reassigned_from_identity_id`,
  `reassigned_by`, `reassigned_at`, `reassignment_reason`), not a history list; `POST
  …/reassign` returns the **whole request detail**, the row lives in `approvals[]`. The routing
  preview exposes `steps` + `skipped` + `admin_fallback` (no `route` key).
- `verification` on a remediation task is per kind: `granted` for a sync-detected grant,
  `removed` / `still_present` for a revoke. The timeline event is *verified by sync*, not
  *granted*. Only a live smoke caught the revoke value on a grant — add the detected-grant
  assertion to the unit suite whenever that vocabulary changes.
Gotchas learned in Phase O (connector pack):
- The branch lives in a **worktree** (`/projects/simplified-iam-connectors`, branch
  `connectors-pack`) next to main. Its compose project is named after the directory
  (`simplified-iam-connectors`; containers `simplified-iam-connectors-app`, `-mock-scim`,
  `-mock-google`), and a sandbox overlay in `/tmp/sia-connectors/` binds the app to host port
  **8096** so main's `simplified-iam-app` on 8095 keeps running. Run every `docker compose`
  from this directory and name the `-connectors-` container in every `cp` / `exec`.
- `scripts/responsive_check.py` hard-codes `BASE = "http://localhost:8095"` and takes no argument.
  On a feature branch do not edit that shared file; run a `sed`-patched copy against 8096.
- A native `<select>`'s `<option>` elements are **not visible** to Playwright and the open list
  can never be captured, so a screenshot MUST list must not contain option labels. Assert the
  chosen value with `locator('[data-testid="preset-select"]').input_value()` and the labels with
  `locator('... option').all_inner_texts()`; keep the MUST list to visible text (the preset
  panel title, the applied URL path, a field key).
- The Google wizard form has **no** token / Directory base override fields (it targets real
  Google by design), so the UI's **Test configuration** cannot reach `mock-google`; the Google
  evidence is the API smoke (`live_google_smoke.py`, 69 checks). Shot 173b is the review step.
- `AccountOut` list responses intentionally omit `attributes` (Phase A shape).
  Connector-persisted attributes (`lastLoginTime`, `orgUnitPath`, `isAdmin`, flattened
  `customSchemas.*`) are proven by reading the SQLite file back (`sqlite_path()` parses
  `SIA_DATABASE_URL` `sqlite+aiosqlite:///…`) — `live_google_smoke.py` has the pattern.
- The host cannot resolve `mock-scim` / `mock-google`; the app dials those compose names. A
  host-run script that needs the mock reads the container IP with `docker inspect`
  (`_mock_base()` in `phase_o_screenshots.py`), but the **Google** mock checks `aud` against what
  the app sent, so its service-account endpoint must be told the base the *app* uses
  (`SIA_APP_GOOGLE_BASE`, default `http://mock-google:8080`), not the host-side IP.
- The `preset-applied` panel (`SourceWizard.tsx`) renders the preset's notes ("Pre-fills the
  endpoint, field mapping and paging. Credentials are always entered by you."); that sentence is
  a stable MUST for the preset-picker shots.
- The SCIM / Google forms put the control **after** its hint under a bare `<label>` (no
  `htmlFor`): target `label:has-text(...)` then
  `following-sibling::*[1][self::input or self::textarea]` — `field_input()` in
  `phase_o_screenshots.py` is the one helper (`_CONTROL_XPATH`).
- `connector_secret` is capped at 64 KB because a service-account key file is ~1.7 KB; the
  Google key is the **whole JSON file** (the connector needs `client_email` *and*
  `private_key`). `ScimConfig` / `GoogleWorkspaceConfig` are `extra="forbid"`, so the secret goes
  in `connector_secret`, never in `connector_config`.

Gotchas learned in Phase O run 2 (polish + docs pages, worktree `-o2`):
- Every HR source's auto-created profile is named **`HR feed profile`** (the template's fixed
  name) and `identity_profiles.name` is UNIQUE. A volume that already holds an HR source (the
  screenshot script's seed, for one) makes `live_hr_feed_smoke.py`'s template `PUT
  /api/identity-profiles/{id}` 500 on the second one. Delete the stale HR source first (its
  profile goes with it); the collision itself is a run-1 product limit worth a follow-up row.
- An **authoritative** source never shows uncorrelated accounts from a bad rule — its sync
  creates and links an identity per record; the rules only pick among existing identities. To
  see the explanation on one, delete an identity after the sync (`DELETE /api/identities/{id}`,
  the accounts become uncorrelated).
- A screenshot re-run on a rebuilt image changes the bytes of frames whose content did not
  change (text anti-aliasing in badges: 15×9 px, 61×38 px, max delta ≤ 20 over one panel).
  Diff with `ImageChops.difference(...).getbbox()` and view the crop before claiming "same
  content"; `www check-generated` needs the copies re-synced even for AA-only changes.
- `mint dev` on a custom port and `phase_o_screenshots.py` both resolve the compose mocks
  through `docker inspect`; `SIA_CONTAINER_PREFIX=simplified-iam-o2-` is what makes the
  worktree's containers found by name. Pass the base URL as `argv[1]` — the module reads it at
  import time.

Gotchas learned in Phase W (marketing site, `www/`):
- Lighthouse only audits the **light** theme. The dark `ink-faint` (#64748b) was 3.2:1 on the
  dark surfaces and nothing reported it until axe-core ran with `color_scheme="dark"`. Run axe
  on every page in both themes at 360 and 1440 (`/tmp/axe_all.py` pattern: inject
  `node_modules/axe-core/axe.min.js`, `axe.run` with the wcag2a/aa + wcag21a/aa + best-practice
  tags). Contrast must be computed on **all** the surfaces a token can sit on: `surface`,
  `surface-subtle`, `surface-sunken` and `brand-50` (the filter chips). Fix the token in
  `global.css`, never the class on one element — `text-fg-muted` sits on `bg-surface-sunken`
  in a dozen places.
- Lighthouse 12 has no `--preset=mobile`: the choices are `perf`, `experimental`, `desktop`;
  mobile is the **default** when the flag is omitted. `--preset=mobile` fails with "Invalid
  values" and writes no JSON, so a loop that ignores the exit code reports nothing.
- The 404 page scores SEO 66 on `is-crawlable` because it is `noindex` on purpose; Lighthouse
  does not expect a 404 URL to be un-indexable. Not a regression. Also suppress the canonical on
  that page (`{!noindex && <link rel="canonical">}`) — a `noindex` page with a canonical is a
  contradiction.
- A scrollable `<pre>` with no focusable content is an axe **serious** violation
  (`scrollable-region-focusable`): a keyboard user cannot scroll it. `CodeBlock.astro` owns
  every code block (`tabindex="0"` + `aria-label`); do not hand-roll `<pre>` in a page. The same
  applies to any `overflow-x-auto` **table card** that actually overflows at 360 px — wrap it in
  `TableFrame.astro` (`tabindex="0"`, `role="region"`, label from the section heading). Do not add
  `focus-visible:outline-none` / `ring-*` on top: the utilities beat the global
  `:focus-visible { outline-brand-600 }` base rule and leave **no** visible indicator.
- A flex/grid item defaults to `min-width: auto`, so a card holding a wide `<pre>` or `<table>`
  grows to the content's intrinsic width instead of letting the child scroll: `/get-started`
  scrolled to 598 px at 360 px. `min-w-0` on every flex column between the grid and the `<pre>`
  (`CodeBlock`, `Step`, the page's own column divs); check with
  `document.documentElement.scrollWidth === clientWidth` at 360.
- A page crawler's "settle lazy images" step has two traps. Waiting for
  `document.images.every(i => i.complete)` **at every scroll step** burns the full timeout once per
  step (a lazy image far below the viewport is legitimately incomplete until reached): 8 min per
  page on `/features`, looks like a hang (0.1 % CPU). A single `setInterval` pass from one
  `evaluate` outruns Chromium's paint and the lazy images it skipped past **never load** (false
  "broken image"). One `scrollTo` per 120 ms from Python, no wait in the loop, one completeness
  wait after: ~9 s per page.
- `npm run check` fails when `src/content/changelog.json` is older than `CHANGELOG.md`. Edit
  the root CHANGELOG, then `node scripts/gen-changelog.mjs` and commit both.
- `git diff --stat docs-site..www -- <protected paths>` is a **tip-to-tip** comparison, so it is
  only empty while `www` sits directly on the current `docs-site` tip. When `docs-site` moves on
  (or `www` was rebased onto an older base), the command reports the drift even though no `www`
  commit touched the protected paths — that is not a violation, but it fails the brief's literal
  check. Before the final report: `git rebase docs-site www` (the `www` track only touches `www/`,
  `CHANGELOG.md`, `.github/`, `README.md`, `AGENTS.md`; the replay conflicts in `CHANGELOG.md` /
  `AGENTS.md` are both-sides-appended, keep both blocks), then re-run the literal command.
  Backup first: `git branch backup-www-before-rebase`.
- `prettier --check` has no Python parser, so `www/scripts/*.py` ride on the backend lint gate
  (`uv run ruff check . ../scripts ../www/scripts`); the `www` job itself only checks JS/Astro.
- `rm -rf node_modules` for the AC1 clean `npm ci` **breaks the live :4321 dev server** without
  killing it: Vite keeps running on its previous module graph and serves an error overlay
  (or, on a later `npm ci`, dies silently with nothing in its log). Restart it **after** the
  last `npm ci`/build of the session, detached (`setsid nohup npx astro dev --host 0.0.0.0
  --port 4321 > /tmp/astro-dev.log 2>&1 &`), and poll for HTTP 200: the first start after
  `npm ci` re-optimises dependencies and takes ~15 s — a check at 5 s reports a false 000.
  Never run `npm run build` while the crawler is running: it rewrites `dist/` under it.
  Assert on the page *content* after a restart (`grep -c "Cannot find module"` must be 0),
  not only on the status code.

Gotchas learned in the Phase H run 2 polish pass (0.9.1):
- Approval rows carry `decided_by` / `reassigned_by` as the **login**, and an identity's
  `username` is the email — the login → identity link is `users.identity_id`, readable only
  through `GET /api/users` (admin). `identitiesApi.displayNameForLogin` maps it for admins;
  other roles keep the login rather than firing a 403.
- `GET /api/users` returns a **bare array** (Phase A shape), but `usersApi.list()` is typed
  `{items, total}`. Read it with `Array.isArray(page) ? page : page.items`.
- A screenshot script resolves `BASE` from `sys.argv` at import time. `import
  phase_h2_screenshots` in a probe **without setting `sys.argv` first** points it at
  `http://localhost:8095` — the host project. Set `sys.argv` before the import.
- `main` moves while a polish branch is open: `git diff --stat main..h2-polish -- backend/app`
  then shows *main's* new commits in reverse. Compare against the branch's own base
  (`e0efb30`) and report both numbers.

Gotchas learned in the Phase O run 2 host-review fixes (polish pass 1, worktree `-o2`):
- A frame that "ends in whitespace" needs a **pixel** check on the saved file, not a DOM
  box: `assert_ends_in_whitespace` samples the bottom rows of the page column per column
  (page bg + card white are both "empty"; a row's border or text is not). The sidebar nav and
  a table's own box are **inner scrollers** — a line they clip is invisible to a `main`-only
  `assert_no_cut_lines`; `reveal_inner_scroller_lines` scrolls them from both edges.
- `frame_above(page, selector, top_selector)` fits the viewport to a selector, then, when the
  bottom still cuts a row, scrolls so the *next* element starts exactly at the bottom edge
  (the grid gap above it is the whitespace): that is how 171b / 175b / 178d end cleanly
  without growing past the 1400 px cap (step 3 with 13 field rows needs 1455).
- The wizard's preset values are **input values and `<select>` labels**, never text nodes:
  `wait_for_selector("text=apiXX.successfactors.com")` times out. Assert with
  `field_input(page, label).input_value()` and `select.evaluate("el =>
  el.selectedOptions[0].textContent")`; on step 2 `main select` is `[auth type, HTTP method,
  paging strategy]` in that order. The `preset-select` exists on **step 1 only** — check its
  options before clicking Continue. Continue is locked on step 2 until a secret is typed.
- `scripts/gen_docs_reference.py` renders the "All N screenshots … 1440 × 900" sentence
  into `reference/screenshots.mdx`; once a frame grows to fit a step, that sentence (and the
  same one in `contributing/docs-site.mdx`) is false — the gate does not see prose. Grep
  every page for a number before the recapture changes what it describes.
- A per-step `validateStep` that demands the secret is why the preset's field map (step 3)
  cannot be shown in the same frame as its endpoint (step 2): two frames, 178c / 178d.
- A caption may describe **only what the frame shows**. A closed native `<select>` displays one
  label — "the other vendors are in its option list" is a claim about the DOM, not the frame.
  Write the caption from the PNG (tile order, the selected tile, what the panel under it says),
  and quote a label exactly as the UI prints it (`user groups attribute`, not `groups[]`).
- A stale frame is a frame whose **page changed under it**: shot 42 (step 1) predated the
  `Start from a preset` panel and showed the step without it. When a phase adds a panel to a
  step, grep the captions for every shot of that step and recapture them in the same pass.
- "What does the stat count" must be read in the connector, not inferred from its name: SCIM's
  `pages` = Users pages + Groups pages; Google's `pages` counts **every** paged Directory list
  (users, groups, each group's members, the role list, role assignments); the README's "four
  pagination strategies" was a count from before `odata_next_link` existed — count the enum in
  `schemas/source.py` and grep every page for the old number.
- `git commit` from a shell step that the 30 s limit cuts **never runs**: the `git add` lands,
  the commit does not, and no process is left to wait for. Give the step a long `timeout` when
  pytest is refreshing the index in the same tree.

Gotchas learned in Phase O2 (delta aggregation, worktree `-o2-delta`):
- BER INTEGER is **signed** two's complement. `deploy/mock-ldap/app.py`'s `_integer` /
  `_enumerated` originally used `value.to_bytes(..., signed=False)`, so the first messageId
  whose high bit is set (128) was encoded as `02 01 80` — which the peer reads as **-128** —
  instead of `02 02 00 80`. ldap3's per-process messageId counter reaches 128 after ~31
  two-search connections, so every delta smoke/screenshot that ran more than a handful of
  LDAP syncs failed with "LDAP server unreachable: invalid messageId received" while a single
  fresh search still worked. Fix: `length = max(1, (value.bit_length() + 8) // 8)` +
  `to_bytes(length, "big", signed=True)` (the `+8` reserves the sign byte).
- The first LDAP delta run (no stored state) still goes through the **delta path**, not the
  full path: `_delta_input` returns `{"watermark": None, "cookie": None}` when `enabled` and
  no state exists, so `ldap_fetch` runs `_fetch_delta` with a `None` watermark, which does the
  cheap id+timestamp read to capture the watermark *and* the full attribute read. That is
  correct (the watermark must be established on run 1), just don't expect `delta=false` on the
  first LDAP sync unless the state row is absent — the connector reports `used_delta=False` /
  `full=True` but still read `modifyTimestamp`.

## Code conventions

- Commit messages carry the phase scope (`feat(j): ...`, `fix(j): ...`, `docs(j): ...`);
  keep the real commit log (rebase + `git merge --ff-only`, never squash).
- Backend layout: `app/core/` (settings, security, audit, workers), `app/models/` (SQLAlchemy,
  one aggregate per file), `app/schemas/` (Pydantic), `app/routers/` (≤400 lines each),
  `app/services/` (connectors, sync, correlation), `alembic/` migrations, `tests/`.
- Python 3.12 syntax, typed everywhere, docstrings on public functions. Ruff-clean.
- Frontend: `src/api/` (typed client), `src/components/` (design system), `src/views/` (pages),
  `src/App.tsx` routes. Tailwind utility classes; no inline hex; theme via CSS variables +
  `dark:` variants.
- API shapes: consistent `{items: [...], total: n}` for lists; errors `{detail: "..."}`.
- New tables = Alembic migration + model + schema + router + tests.

## Testing bar

- Every connector gets unit tests with mocked transport (no live directory/tenant needed).
- Sync apply semantics get table-driven tests (upsert, missing-guard, correlation order).
- Auth gets tests: local login, lockout, LDAP PTA (mocked bind), OIDC (mocked JWKS/ID token).
- UI: at minimum `npm run build` + a smoke walkthrough script that logs in and hits each page
  API. Manual browser check encouraged (Playwright is available in the container).

## Definition of done (per phase)

1. `uv run pytest -q` — all green, output pasted.
2. `npm run build` — green, output pasted.
3. `docker compose up -d --build` — healthy; login + core pages reachable.
4. Phase brief acceptance items individually confirmed (say how: command or screenshot).
5. `CHANGELOG.md` updated; `README.md` current; `git log` shows the work.
