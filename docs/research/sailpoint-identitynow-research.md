# SailPoint IdentityNow — Research Digest

> Researched 2026-12-23 from SailPoint's public documentation (SaaS admin help, connector guides,
> developer docs). Purpose: ground the clean-room build of Simplified-IAM in how a mature
> identity-governance product actually models the domain. This is a study of concepts and
> behavior, not a copy of SailPoint code or UI.

## 1. What IdentityNow is

A multi-tenant SaaS identity-governance platform ("Identity Security Cloud", now marketed as
SailPoint Human Fabric). Its job: give an organization a complete, correlated view of **who has
access to what** across every connected system, then govern that access — certify it, request it,
provision it, and revoke it.

The product rests on four pillars:

1. **Sources & connectors** — connect to systems of record (HR, Active Directory, Entra ID,
   applications, flat files, REST APIs) and aggregate their accounts and entitlements.
2. **Identity warehouse** — correlate accounts to identities, build a clean identity profile per
   person, and process that data into a queryable model.
3. **Access model** — entitlements → access profiles → roles, so access can be governed in
   business terms rather than raw group names.
4. **Governance** — certification campaigns, access requests with approvals, lifecycle
   automation, policy (SoD) enforcement, and audit.

## 2. Core object model

### 2.1 Source

A connected system. Key attributes: name, description, owner, type/connector, whether it is
**authoritative**, account schema, correlation config, connector config + credentials, and
aggregation schedule. A source's accounts and entitlements are what aggregation loads.

**Authoritative sources** are special: they are a complete list of users (HR feed, corporate AD).
Each authoritative source gets an **identity profile**, and an identity is created for each of its
accounts. Identity profiles are prioritized; an identity belongs to exactly one profile — the
highest-priority profile whose authoritative source has a correlated account for them.

### 2.2 Account

One row per user/object on a source (an AD user, an Entra user, a CSV line). Has a **native
identity** (account ID) and attributes per the source's account schema. Accounts are linked to
identities by **correlation**; unlinked accounts are "uncorrelated" and excluded from governance
until resolved. Account attributes cannot exceed 128 characters.

### 2.3 Entitlement

An access right on a source: a group, role, permission, app role, license. Has a name, description,
type, and privilege classification. Entitlements are the atoms of the access model. Aggregating
groups/roles as entitlements is what makes access review meaningful.

### 2.4 Access profile & role

- **Access profile**: a named bundle of entitlements **from a single source** ("Accounting –
  Transaction Entry"). Has owners, a description, request/approval settings.
- **Role**: a bundle of access profiles (and/or entitlements) across sources, assignable
  automatically by criteria (attribute-based membership) or manually. Roles are the business-level
  way to grant birthright access.

Access profiles and roles are granted via lifecycle states, role criteria, access requests, or
detection during identity processing (a user already holding all entitlements "has" the profile).

### 2.5 Identity & identity profile

An identity is a person (or service) with attributes: uid (username), email, displayName, firstname,
lastname, manager, department, location, lifecycle state, plus custom attributes. Identity
attributes are **mapped from account attributes** on any source (e.g., name from HR, email from AD),
with optional **transforms** (ToLower, E.164 phone, ISO country, remove diacritics) and rules.

Required identity attributes: username (uid, unique), work email, last name.

An identity profile also decides **sign-in behavior** for its identities:

- username & password (local registration),
- **Directory Connection** — pass-through authentication (PTA) against a chosen source,
- **MFA** via authenticator app.

### 2.6 Lifecycle state

A per-profile state machine: pre-hire, active, leave of absence, terminated, archived (custom
states allowed). Entering a state can enable/disable/delete source accounts, remove access, and
grant access profiles — the automation backbone for joiner/mover/leaver.

### 2.7 Certification campaign

A governance event: a set of reviewers certify access for a population (or specific sources/
entitlements). Reviewers decide **approve** or **revoke** (with comment) per item; revocations feed
remediation. Campaigns have status, due dates, filters, escalation, and reports.

## 3. Authentication & SSO

### 3.1 Pass-through authentication (PTA)

Users sign in with their **network password**; the platform delegates verification to an
authentication source. Supported PTA sources include Active Directory, Microsoft Entra ID,
OpenLDAP, SunOne, and even Web Services / Okta / Salesforce. PTA is configured **on the identity
profile** (Sign-In Method → Directory Connection → Authentication Source). Lockout settings apply
and should match the directory's policy. PTA also enables password-expiry enforcement and password
sync groups (change network password and platform password together).

### 3.2 SAML SSO (service provider mode)

The platform can act as a SAML service provider against any IdP (Entra AD, Okta, ...). Required
IdP data: entity ID, login URL (Post/Redirect), logout URL, signing certificate (PEM). Options:
identity mapping attribute, binding, NameID format, authn context, just-in-time account
provisioning on first SSO. Sessions via IdP expire after 90 days. Emergency access: `?prompt=true`
bypasses the IdP for elevated users.

### 3.3 MFA & password reset integrations

TOTP via authenticator apps for elevated users; Duo/Okta Verify/RSA/Symantec VIP integrations for
password reset and unlock. Session defaults: 12 h max, 15 min idle (configurable).

**Design implication for Simplified-IAM:** implement local auth, LDAP/AD **bind-based PTA**, and
**Entra OIDC** (modern equivalent of the SAML story; OIDC is what Entra recommends for new apps).
Skip SAML and MFA integrations in v1.

## 4. Aggregation (sync)

Three modes:

| Mode | Behavior |
|---|---|
| Optimized (default) | Fetch all records; skip unchanged accounts; correlation not re-evaluated for skipped rows |
| Unoptimized | Recalculate correlation and manager correlation for every account |
| Delta | Only changed/added/removed records (source-dependent) |

Operational features: schedules (daily/interval/weekly/monthly with start time), manual runs,
in-flight cancellation, aggregation history, **account deletion** with a safety percentage
("cancel the run if more than N% of accounts would be deleted"), and filtering best practices
(only aggregate active users, off-peak schedules, delta where available).

**Design implications:** a `sync_runs` table with stats and errors; scheduled + manual runs;
percentage-based deletion guard; every run recorded; deterministic apply semantics (upsert +
link, never destructive by default).

## 5. Correlation

Correlation matches accounts to identities by comparing an **account attribute** to an **identity
attribute** (operation: Equals, case-insensitive by default). Multiple criteria are evaluated in
order; first match wins. Correlation must be configured before the first aggregation; changing it
later requires an unoptimized re-aggregation. A "Test" feature estimates the correlation rate on a
sample. Uncorrelated accounts are surfaced in a report for remediation. Entra's default: account
`userPrincipalName` → identity `email`, then `mail` → `email`.

**Design implications:** ordered correlation criteria per source (`account_attr` ↔
`identity_attr`), correlation preview/test, uncorrelated-accounts view, exact-match semantics with
case-insensitive comparison.

## 6. Connector deep dives

### 6.1 Delimited File

Reads account/group data from a file. Configuration:

- **Parsing type**: delimited (delimiter char, e.g. `,` `\u0009`) or regular expression with groups.
- **Columns**: header-derived or explicit; renameable.
- **Filtering**: number of lines to skip, filter-empty, comment character (`#` default), filter
  string (e.g. `department == "Marketing"` excluded).
- **Merging**: multi-row merge keyed by index columns (sorted flag, ignore case).
- **Account schema defaults**: `id` (account ID), `name` (account name), givenName, familyName,
  e-mail, location, manager, `groups` (multi-valued entitlement), `IIQDisabled`.
- **Group schema**: id, name, displayName, description, entitlements, groups, permissions.
- No default correlation rule — the admin must define one.
- Data loaded via file upload utility or manual aggregation; files < 500 MB.

### 6.2 LDAP

- **Connection**: host, port (389 default), authorization type: Simple (service account DN +
  password), SASL EXTERNAL (client certificate + private key + passphrase), or None; optional TLS.
- **Search scope**: account search DNs (multiple allowed) + optional LDAP filter; group search DNs
  separately. At least one account search DN required.
- Supports delta aggregation, machine accounts, retry configuration, and account
  move/rename, unlock, create operations (provisioning).
- Entitlements via group membership (memberOf), multi-group schemas supported.

### 6.3 Active Directory (direct)

- Runs via **IQService** (a Windows service in the customer domain) or serverless configuration;
  architecture: SailPoint ↔ Virtual Appliance/CCG ↔ IQService ↔ domain controllers.
- **PTA settings**: optional partial resource object (limited attributes for speed), authentication
  attributes.
- **Aggregation**: partitioning (multi-host account aggregation groups), delta aggregation,
  forest/domain settings, gMSA service accounts, TLS hardening.
- **Provisioning**: full account lifecycle incl. Exchange mailboxes, Skype, contacts, gMSA,
  password policies, rollback of partially created accounts.
- **Permissions**: service account needs read + write (for provisioning) + special permissions for
  delta aggregation and mailbox management.

### 6.4 Microsoft Entra ID

- **OAuth 2.0 grant types**: client credentials, refresh token, JWT certificate credentials
  (client ID + certificate + private key + passphrase). Domain name (e.g.
  `contoso.onmicrosoft.com`). Optional Continuous Access Evaluation.
- **Aggregation**: users, groups (security/M365/distribution/mail-enabled-security), group
  hierarchy, app roles, administrative units, directory roles, service principals, managed
  identities, access packages, PIM. Delta aggregation; page size (default 100); batch size tuning;
  filters. Default correlation: `userPrincipalName` → email, `mail` → email.
- Also governs M365/Exchange Online/Teams, licenses (service plans), B2B guests, and non-human
  identities (AI agents, service principals).

### 6.5 Web Services (generic REST)

The most flexible connector; configured as a set of **HTTP operations**:

- Operation types: Test Connection, Account Aggregation, Account Delta Aggregation, Group
  Aggregation, Resource Aggregation, Get Object, Create/Update/Delete/Enable/Disable/Unlock
  Account, Change Password, Add/Remove Entitlement, Custom Authentication, Pass-Through
  Authentication.
- Each operation: name, type, context URL (relative to base URL; supports placeholders like
  `$application.accesstoken$`), HTTP method, headers (key/value), body (form-data or raw; JSON or
  XML), and **response configuration**: root path (JSONPath/XPath), success codes (`2**` default),
  response mapping (schema attribute ← attribute path), XPath namespace mappings.
- **Paging**: limit-offset, response markers, or response-header links; configured as steps using
  keywords (`$response.x$`, `$limit$`, `$offset$`, `$endpoint.fullUrl$`, `TERMINATE_IF`,
  `$RECORDS_COUNT$`, `NO_RECORDS`), operators, and per-line statements.
- **Partitioning**: static partitions or dynamic (get-partition operation) for parallel aggregation.
- Customizers (before/after-operation scripting), datasets/resources for multi-group objects,
  cookie support, cURL and GraphQL request modes.

## 7. Access governance in practice

- **Entitlements** are reviewed/certified, classified by privilege, described in business terms.
- **Access profiles** group entitlements for requests and roles; disabled profiles can't be
  requested. Changes require identity processing to take effect.
- **Roles** assigned by criteria or manually; birthright roles grant at lifecycle entry.
- **Certifications**: reviewers approve/revoke; revocation requires a comment; campaigns track
  completion and generate reports.
- **Lifecycle states** automate enable/disable/delete + access grants per state; "remove all
  access" for terminated/archived; excluded access profiles are preserved.
- **Policy (SoD)**: policies define conflicting access pairs; violations flagged/reported.
- **Audit**: every meaningful action recorded; reports; search across identities/access.

## 8. What Simplified-IAM adopts, adapts, and defers

| SailPoint concept | Simplified-IAM v1 |
|---|---|
| Sources + connectors | ✅ core: delimited file, LDAP/AD, Entra, Web API |
| Aggregation (optimized/unoptimized/delta) | ✅ full snapshot with change detection; delta deferred |
| Account deletion guard | ✅ percentage threshold + missing-account report |
| Correlation (ordered criteria) | ✅ per-source ordered criteria + test/preview |
| Identity profiles (authoritative) | ✅ simplified: one profile per authoritative source, attribute mappings |
| Lifecycle states | 🔶 simplified model (active/inactive + state label) |
| Entitlements / access profiles / roles | ✅ entitlements + access profiles; roles simplified |
| Certifications | ✅ campaigns with approve/revoke + comments |
| PTA (directory auth) | ✅ LDAP/AD bind + Entra OIDC |
| SAML SSO | ❌ deferred (OIDC covers Entra) |
| Provisioning / write-back | ❌ out of scope v1 (read-only connectors) |
| Password management / MFA integrations | ❌ deferred |
| Workflows / rules engine / transforms | 🔶 fixed transform set only |
| Virtual appliances / IQService | ❌ not needed — direct connections from the app |
