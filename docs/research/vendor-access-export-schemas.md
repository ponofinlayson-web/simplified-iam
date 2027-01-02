# Vendor user access export schemas (Role Catalog vendors)

Research record behind the shipped verified export schemas
(`backend/app/data/export_schemas/`). For every vendor in the role catalog this is the
exact shape of the vendor's own user access export — the CSV/XLSX an admin console
produces, or (when the vendor ships no file export) the canonical API/CLI/SQL output an
operator saves to a delimited file for Simplified-IAM to ingest.

Reviewed 2027-01-02 by six parallel research passes; every vendor names its primary
documentation source. `confidence` means: **verified** = the vendor's documentation
states the column list verbatim; **partial** = the export is documented but the full
column list is not published (best-documented default set); **inferred** = no native
file export (`format: api_only`) and the columns are the documented API object's fields.
Admins can correct any of it in-app (Sources → Verified export schemas): descriptions,
entitlement columns and privileged flags are per-tenant edits over this shipped data.

Vendors: 24. Columns marked *Entitlement* load into Entitlements; columns
marked *Privileged* flag those values as privileged access (certification focus,
privileged-exposure risk). Privileged implies entitlement.

## Atlassian (`atlassian`)

- **Export**: User list CSV export (Atlassian Administration > Directory > Users > More actions > Export users)
- **Format**: `csv`, delimiter `,`
- **Confidence**: verified
- **Docs**: https://support.atlassian.com/organization-administration/docs/export-users-from-a-site/
- **Product**: Cloud administration

Notes:

- Produced in the admin UI: Atlassian Administration (admin.atlassian.com) > Directory > Users > More actions > Export users; pick a single site or unit, choose All users or Only users in selected groups, choose user status scope (All users / Only active users), optionally tick additional data 'Group membership' (with optional 'Pivot to column') and 'App access and role'; the CSV is delivered by email ('We'll email you when your CSV file is ready to download'). Requires Organization admin, Unit admin, Site admin or User access admin role.
- Multi-value behavior: default 'Group membership' column is a comma-separated list of groups; the '[App name] - [workspace name]' role column is a comma-separated list when a user holds multiple roles in a workspace. With 'Pivot to column' selected, group membership expands so 'Group membership' becomes 'Group name' and a new 'Group id' column is added (one row per user-group pair).
- Entitlement/privileged flags: 'Org role' carries organization admin roles (None, Org Admin, Site Admin, Unit Admin) and '[App name] - [workspace name]' carries per-workspace access types including Admin and User access admin (plus app-specific roles Basic, Contributor, Stakeholder, Viewer, Customer) - both are privileged because their value space contains administrative roles. Group membership columns are entitlements (access via groups) but not privileged.
- Configurability caveats: two optional add-on selections change the column set - omitting 'Group membership' and 'App access and role' yields the core columns only; 'Pivot to column' changes shape from one-row-per-user to one-row-per-group-membership. 'Last seen in [App name] - [workspace name]' and '[App name] - [workspace name]' are per-app template headers instantiated once per app workspace the org has.
- Managed accounts, and group memberships for the organization as a whole, have their own separate exports (Export managed accounts; Export members from authentication policies); this export covers the site/unit user list as documented on the cited page.

Columns:

| Column | Description | Maps to | Entitlement | Privileged |
|---|---|---|---|---|
| `User id` | The unique identifier (Atlassian account ID) for a user. | native_id |  |  |
| `User name` | The user's name as shown in the directory. | display_name |  |  |
| `email` | The user's email address (header is lowercase in the docs). | email |  |  |
| `User status` | Status of the user in the organization: Active, Suspended or Deactivated. | is_active |  |  |
| `Added to org` | Date the user was added to the organization's user list (day, month, year). | — |  |  |
| `Org role` | Admin role the user has in the organization: None, Org Admin, Site Admin or Unit Admin. | — | yes | yes |
| `Last seen in [App name] - [workspace name]` | Date the user last viewed the app's workspace for at least 2 seconds, or 'Never accessed'. | — |  |  |
| `[App name] - [workspace name]` | Type of access the user has to the app workspace: None, Guest, User, Admin, User access admin, or app-specific roles such as Basic, Contributor, Stakeholder, Viewer, Customer (comma-separated if multiple). | — | yes | yes |
| `Group membership` | Comma-separated list of groups the user is a member of (default format, no pivot). | — | yes |  |
| `Group name` | Single group the user is a member of (replaces Group membership when 'Pivot to column' is selected). | — | yes |  |
| `Group id` | Id of the group the user is a member of (only present when 'Pivot to column' is selected). | — | yes |  |

Sources:

- https://support.atlassian.com/organization-administration/docs/export-users-from-a-site/
- https://support.atlassian.com/organization-administration/docs/export-user-accounts/

---

## AWS (`aws`)

- **Export**: AWS IAM account authorization details (UserDetailList from aws iam get-account-authorization-details)
- **Format**: `api_only`
- **Confidence**: verified
- **Docs**: https://docs.aws.amazon.com/IAM/latest/APIReference/API_GetAccountAuthorizationDetails.html
- **Product**: IAM job functions

Notes:

- Produced via CLI/API: there is no native CSV export of IAM users; the canonical export is the single JSON document from 'aws iam get-account-authorization-details' (IAM GetAccountAuthorizationDetails API), whose response contains UserDetailList.member.N (the IAM users) alongside GroupDetailList.member.N, RoleDetailList.member.N and managed-policy detail lists; the saved artifact is a JSON document even though this ingest contract is flagged api_only because no delimited export exists. Alternative: list-users plus list-attached-user-policies / list-groups-for-user per user. IAM Identity Center users and permission sets are separate (sso-admin APIs: ListUsers, ListPermissionSets, ListAccountAssignments) and are not part of this document.
- Multi-value behavior: UserDetailList is an array of UserDetail objects; GroupList.member.N is an array of group-name strings; AttachedManagedPolicies.member.N is an array of AttachedPolicy objects (PolicyName, PolicyArn); UserPolicyList.member.N is an array of PolicyDetail objects (PolicyName plus a PolicyDocument JSON string). Flattening requires joined values with a separator or one row per group/policy attachment.
- Flag rationale: GroupList is entitlement (group membership is the path through which the user receives policies); AttachedManagedPolicies and UserPolicyList are entitlement+privileged because their values ARE permission grants (managed policy ARNs range up to AdministratorAccess and inline policy documents define permissions verbatim); PermissionsBoundary is left unflagged because it caps the user's permissions rather than granting them.
- Caveats: the response is paginated (IsTruncated/Marker) and dumps account-wide authorization data, so it is sensitive to store; UserName is documented as the friendly name while UserId is the stable unique identifier; PasswordLastUsed exists on the User object (GetUser/list-users) but is NOT a member of UserDetail, so it is not a column of this export; the full member list below is enumerated by the API_UserDetail reference page (confidence=verified).

Columns:

| Column | Description | Maps to | Entitlement | Privileged |
|---|---|---|---|---|
| `Arn` | The Amazon Resource Name (ARN) of the user; ARNs are unique identifiers for AWS resources. | — |  |  |
| `AttachedManagedPolicies` | A list of the managed policies attached to the user (AttachedPolicy objects: PolicyName, PolicyArn). | — | yes | yes |
| `CreateDate` | The date and time, in ISO 8601 date-time format, when the user was created. | — |  |  |
| `GroupList` | A list of IAM groups that the user is in (array of group-name strings). | — | yes |  |
| `Path` | The path to the user. | — |  |  |
| `PermissionsBoundary` | The ARN of the policy used to set the permissions boundary for the user (AttachedPermissionsBoundary object); caps permissions rather than granting them. | — |  |  |
| `Tags` | A list of tags associated with the user (Tag objects, maximum 50). | — |  |  |
| `UserId` | The stable and unique string identifying the user. | native_id |  |  |
| `UserName` | The friendly name identifying the user. | account_name |  |  |
| `UserPolicyList` | A list of the inline policies embedded in the user (PolicyDetail objects with PolicyName and PolicyDocument). | — | yes | yes |

Sources:

- https://docs.aws.amazon.com/IAM/latest/APIReference/API_GetAccountAuthorizationDetails.html
- https://docs.aws.amazon.com/IAM/latest/APIReference/API_UserDetail.html
- https://docs.aws.amazon.com/cli/latest/reference/iam/get-account-authorization-details.html

---

## Cloudflare (`cloudflare`)

- **Export**: Account members (GET /accounts/{account_id}/members, flattened to a delimited/JSON file)
- **Format**: `api_only`
- **Confidence**: inferred
- **Docs**: https://developers.cloudflare.com/api/accounts/members/methods/list
- **Product**: Cloudflare account (CDN / Zero Trust)

Notes:

- No native CSV/XLSX export of account members exists in the Cloudflare dashboard; a file is produced by calling GET /accounts/{account_id}/members (https://api.cloudflare.com/client/v4/accounts/{account_id}/members) with an API token (accepted token permissions include 'Account Settings Read') or API key (X-Auth-Email/X-Auth-Key) and flattening result[] to CSV/JSON. The response is the standard envelope {errors, messages, success, result_info, result}.
- Multi-value: roles is an array of role objects ({id, name, description, permissions}); policies is an array of policy objects each containing permission_groups[] (with name and meta.label) and resource_groups[]. When flattened, join role names (roles[].name) and permission-group names (policies[].permission_groups[].name) with a separator of choice.
- Entitlement flags: roles (e.g., 'Account Administrator' - 'Administrative access to the entire Account') and policies (access policies binding permission_groups such as 'Zone Read' to resource groups) ARE the member's access. is_privileged=true on both: the roles column can carry 'Account Administrator' and policies can bind administrative permission groups, so rows with admin roles/admin permission groups must be treated as privileged.
- status is the member's status in the account: 'accepted', 'pending', or 'rejected' (values from the documented filter parameter; response example shows 'accepted') - map is_active = (status == 'accepted').
- result.id is the MEMBERSHIP identifier tag, not the user id; user.id identifies the Cloudflare user (36-char format) and is used as native_id. user.email duplicates the top-level result.email.
- Pagination: per_page maximum is 50 (default 20), so multiple calls may be needed to build a full export file. Fields above are quoted verbatim from the official API reference; confidence is 'inferred' only because there is no native file export.

Columns:

| Column | Description | Maps to | Entitlement | Privileged |
|---|---|---|---|---|
| `id` | Membership identifier tag (result.id) - identifies the membership, not the user. | — |  |  |
| `email` | The contact email address of the user (result.email). | email |  |  |
| `status` | A member's status in the account: accepted, pending, or rejected. | is_active |  |  |
| `user.id` | Identifier of the Cloudflare user account (user.id). | native_id |  |  |
| `user.email` | The user's email address (duplicate of result.email). | — |  |  |
| `user.first_name` | User's first name. | first_name |  |  |
| `user.last_name` | User's last name. | last_name |  |  |
| `user.two_factor_authentication_enabled` | Whether two-factor authentication is enabled for the user. | — |  |  |
| `roles` | Array of account roles assigned to the member (roles[].name, e.g. 'Account Administrator'). | — | yes | yes |
| `policies` | Access policies for the membership, each binding permission_groups[] (e.g. 'Zone Read') to resource_groups[]. | — | yes | yes |

Sources:

- https://developers.cloudflare.com/api/accounts/members/methods/list
- https://developers.cloudflare.com/api/accounts/members/methods/list/index.md
- https://developers.cloudflare.com/api/accounts/members

---

## Confluent Cloud (`confluent-cloud`)

- **Export**: Confluent Cloud IAM Users + Role Bindings (iam/v2 REST API objects)
- **Format**: `api_only`
- **Confidence**: inferred
- **Docs**: https://docs.confluent.io/cloud/current/api.html
- **Product**: Confluent Cloud

Notes:

- Produced via API: no native CSV export exists; a script calls GET https://api.confluent.cloud/iam/v2/users (returns iam.v2.UserList with api_version/kind/metadata/data[] of iam.v2.User) and GET /iam/v2/role-bindings (returns iam.v2.RoleBinding objects; query params principal and role_name are SearchFilter, crn_pattern is required; page_size<=1000 with page_token), then flattens the JSON to CSV/JSONL; the Console 'Users' tab has no bulk download.
- Join/multi-value behavior: each User is one JSON object and each RoleBinding one row, so the access file is long-format; join RoleBinding.principal (pattern ^User:.+$, e.g. 'User:u-111aaa') to User.id. Documented required fields: User = api_version, kind, id, email (+ metadata); RoleBinding = id, metadata, principal, role_name, crn_pattern.
- Flag rationale: role_name is the entitlement column and is privileged because every value is an RBAC role grant whose documented example is the admin role CloudClusterAdmin (the RBAC catalog also includes OrganizationAdmin/EnvironmentAdmin); crn_pattern is the resource scope the role applies to, not the access itself, so it is left unflagged. The documented iam.v2.User object has NO active/disabled field, so there is no is_active column; deactivation must be inferred from elsewhere (e.g. deleted state in metadata, invitations, or license usage).
- Configurability caveats: email is immutable (x-immutable) and auth_type is a readOnly enum (AUTH_TYPE_LOCAL, AUTH_TYPE_SSO); list endpoints accept SearchFilter query parameters and page_size/page_token pagination capped at 1000 items per page, and the column set is fixed by the OpenAPI schema.

Columns:

| Column | Description | Maps to | Entitlement | Privileged |
|---|---|---|---|---|
| `id` | Natural unique identifier of the user (readOnly, e.g. 'u-111aaa'); join key for RoleBinding.principal. | native_id |  |  |
| `email` | The user's email address; immutable (x-immutable) and required. | email |  |  |
| `full_name` | The user's full name (example: 'Marty McFly'). | display_name |  |  |
| `auth_type` | The user's authentication method; readOnly enum AUTH_TYPE_LOCAL or AUTH_TYPE_SSO. | — |  |  |
| `metadata` | ObjectMeta all persisted resources carry, including self (URL) and resource_name (URI/CRN). | — |  |  |
| `api_version` | Schema version of this representation of the resource; readOnly enum iam/v2. | — |  |  |
| `kind` | The object type this REST resource represents; readOnly enum User. | — |  |  |
| `principal` | The principal User the role binding grants the role to; pattern ^User:.+$ (example: 'User:u-111aaa'). | — |  |  |
| `role_name` | The name of the RBAC role bound to the principal (documented example: 'CloudClusterAdmin'). | — | yes | yes |
| `crn_pattern` | CRN that specifies the scope and resource patterns the role binding applies to (example: 'crn://confluent.cloud/organization=.../environment=.../cloud-cluster=...'). | — |  |  |

Sources:

- https://docs.confluent.io/cloud/current/ccloud/get-iam-v-2-user
- https://docs.confluent.io/cloud/current/ccloud/list-iam-v-2-users
- https://docs.confluent.io/cloud/current/ccloud/list-iam-v-2-role-bindings
- https://docs.confluent.io/cloud/current/api.html

---

## Databricks (`databricks`)

- **Export**: Databricks Account SCIM Users (GET /api/2.0/accounts/{account_id}/scim/v2/Users)
- **Format**: `api_only`
- **Confidence**: inferred
- **Docs**: https://docs.databricks.com/api/scim/v1/list-account-users
- **Product**: Data Intelligence Platform

Notes:

- Produced via API: there is no native CSV export; a script calls Account SCIM 'List users' (GET /api/2.0/accounts/{account_id}/scim/v2/Users, API scope: scim, query params attributes/excludedAttributes/filter/sortBy/sortOrder/startIndex/count) and serializes the returned AccountUser JSON objects (wrapper: itemsPerPage/Resources/startIndex/totalResults) to JSON, JSONL, or a flattened CSV.
- Scope caveat: the documented account-level AccountUser object does not include groups or entitlements; groups and entitlements are SCIM attributes of the workspace SCIM User object, so a complete access export needs the account users call plus a per-workspace SCIM pass. Account-admin status is visible in roles (Databricks documents roles as the admin-role indicator).
- Multi-value behavior: emails, roles, groups, entitlements are SCIM arrays of {display, primary, $ref, type, value} objects; at most one email has primary=true. When flattening to CSV, join values with a separator (e.g. ';' or '|') or emit one row per group/entitlement; attributes/excludedAttributes (comma-separated query params) make the returned column set configurable.
- Flag rationale: roles is entitlement+privileged because it carries administrative access (documented as the admin-role indicator); groups is entitlement (membership confers workspace access, including the admins group) but not privileged; entitlements is entitlement but not privileged because its documented API names (workspace-consume, workspace-access, databricks-sql-access, allow-cluster-create, allow-instance-pool-create) are access/compute toggles, not administrative rights.
- Caveats: count is constrained <=100 despite a documented default of 10000; filter supports only eq/co/sw/ne combined with and/or; externalId is reserved and currently not supported; userName is the user's email address and cannot be changed via SCIM PATCH/PUT.

Columns:

| Column | Description | Maps to | Entitlement | Privileged |
|---|---|---|---|---|
| `id` | Databricks user ID; unique ID for a user in the Databricks account. | native_id |  |  |
| `userName` | Email address of the Databricks user, used as the login name; cannot be updated via SCIM PATCH/PUT. | account_name |  |  |
| `displayName` | String that represents a concatenation of given and family names, e.g. 'John Smith'. | display_name |  |  |
| `active` | SCIM boolean indicating whether the account user is active. | is_active |  |  |
| `emails` | Array of email objects (display, primary, $ref, type, value); at most one entry has primary=true. | email |  |  |
| `name.givenName` | Given name of the Databricks user (child attribute of the name object). | first_name |  |  |
| `name.familyName` | Family name of the Databricks user (child attribute of the name object). | last_name |  |  |
| `externalId` | SCIM external ID, reserved for future use and currently not supported by Databricks. | — |  |  |
| `roles` | Array of role objects; Databricks documents it as the indicator that the user (or group) has the admin role. | — | yes | yes |
| `groups` | Array of SCIM group references the user belongs to (workspace SCIM User attribute); membership is the user's workspace access. | — | yes |  |
| `entitlements` | Array of entitlement objects whose documented API names are workspace-consume, workspace-access, databricks-sql-access, allow-cluster-create, allow-instance-pool-create. | — | yes |  |
| `account_id` | Databricks account ID (UUID) that owns the user. | — |  |  |

Sources:

- https://docs.databricks.com/api/scim/v1/list-account-users.md
- https://docs.databricks.com/api/scim/v1/get-account-user.md
- https://docs.databricks.com/api/scim/v1/user
- https://docs.databricks.com/aws/en/security/auth/entitlements

---

## Datadog (`datadog`)

- **Export**: Organization users (GET /api/v2/users, flattened to a delimited/JSON file)
- **Format**: `api_only`
- **Confidence**: inferred
- **Docs**: https://docs.datadoghq.com/api/latest/users/list-all-users
- **Product**: Observability platform

Notes:

- No native CSV/XLSX export exists in the Datadog UI for organization users; a file is produced by calling GET /api/v2/users (List all users, docs page 'List all users') with Datadog API and application keys and flattening the JSON:api response (data[] plus included[]) to CSV/JSON. The docs state the list 'includes all users even if they are deactivated or unverified'.
- Multi-value: each user's roles are data[].relationships.roles.data[] (array of {id, type:'roles'}); role names are resolved from the response's included[] role objects (included[].attributes.name). When flattened, join role names with a separator of choice (e.g., ',' or ';').
- Entitlement flag: relationships.roles carries the user's RBAC roles (included[].attributes.name, e.g. 'Datadog Admin Role'). is_privileged=true because the role set includes the managed administrative role 'Datadog Admin Role' (managed roles named in docs: 'Datadog Admin Role', 'Datadog Standard Role', 'Datadog Read Only Role'); treat rows with admin role names as privileged.
- attributes.status values are 'Active', 'Pending', 'Disabled' (same values as the documented filter parameter); attributes.disabled is a boolean that also encodes deactivation ('Disabled users cannot log in') - use status for is_active and treat disabled=true as inactive.
- No configurability: the field set is fixed by the API schema (attributes: created_at, disabled, email, handle, icon, last_login_time, mfa_enabled, modified_at, name, service_account, status, title, uuid, verified); there is no column selection.
- Fields above are quoted verbatim from the official 'List all users' API reference; confidence is 'inferred' only because Datadog has no native file export, not because the fields are unverified.

Columns:

| Column | Description | Maps to | Entitlement | Privileged |
|---|---|---|---|---|
| `id` | ID of the user (data.id). | native_id |  |  |
| `attributes.name` | The full display name of the user as shown in the Datadog UI. | display_name |  |  |
| `attributes.email` | The email address of the user, used for login and notifications. | email |  |  |
| `attributes.handle` | The unique handle (username) of the user, typically matching their email prefix. | — |  |  |
| `attributes.status` | The current status of the user account (for example, Active, Pending, or Disabled). | is_active |  |  |
| `attributes.title` | The job title of the user (for example, "Senior Engineer" or "Product Manager"). | title |  |  |
| `attributes.disabled` | Whether the user account is deactivated; disabled users cannot log in. | — |  |  |
| `attributes.verified` | Whether the user's email address has been verified. | — |  |  |
| `attributes.mfa_enabled` | Whether multi-factor authentication (MFA) is enabled for the user's account (read-only). | — |  |  |
| `attributes.service_account` | Whether this is a service account rather than a human user. | — |  |  |
| `attributes.created_at` | The ISO 8601 timestamp of when the user account was created. | — |  |  |
| `attributes.modified_at` | The ISO 8601 timestamp of when the user account was last modified. | — |  |  |
| `attributes.last_login_time` | The ISO 8601 timestamp of the user's most recent login, or null if the user has never logged in. | — |  |  |
| `relationships.roles` | Array of role references whose names are resolved from included[].attributes.name (the user's RBAC roles). | — | yes | yes |

Sources:

- https://docs.datadoghq.com/api/latest/users/list-all-users.md
- https://docs.datadoghq.com/api/latest/users.md
- https://docs.datadoghq.com/api/latest/users/

---

## GitHub (`github`)

- **Export**: Organization membership information report (People > Export)
- **Format**: `csv`, delimiter `,`
- **Confidence**: partial
- **Docs**: https://docs.github.com/en/organizations/managing-membership-in-your-organization/exporting-member-information-for-your-organization
- **Product**: Organizations

Notes:

- Produced in the web UI: click your profile picture > Organizations > the organization > People tab > Export dropdown to the right of the search bar > CSV or JSON. Organization owners only. The report is generated from github.com/orgs/<organization>/people (feature shipped October 2021 per the GitHub changelog).
- GitHub's official docs describe the report contents - 'Username and display name details', 'Whether the user has two-factor authentication enabled', 'Whether the membership is public or private', 'Whether the user is an organization owner or member' - but do NOT publish the exact CSV header strings; column names above quote the docs verbatim where names exist (saml_name_id, 'GitHub com verified domain emails') and otherwise use the docs' own wording, so header matching should be fuzzy. Community guidance (KyanComply) confirms: 'GitHub lists what the export contains, but not the exact column headers. Open your file to see what each column is called.'
- Entitlement/privileged flags: the only access-bearing field is the organization owner/member role, flagged is_privileged because organization owners hold full administrative control of the org (docs list it among report contents; community guides treat it as 'Who holds administrative rights?').
- Repository roles and team memberships are NOT in this export - docs and community guides note a review still needs team and repository permission views; outside collaborators and pending invitations are also not part of the members export (outside collaborators appear only on repository People pages).
- The report does not include a last-activity date; that field was removed from the export in September 2025 (community-documented), so older blog posts listing it are out of date.
- GHEC-only extra columns (saml_name_id, GitHub com verified domain emails, and Visual Studio subscription data) depend on the org's configuration (SAML SSO, verified domains, GitHub Connect) and are absent on GitHub Free/Team.

Columns:

| Column | Description | Maps to | Entitlement | Privileged |
|---|---|---|---|---|
| `Username` | The member's GitHub account username (login) - personal handle identifying the account. | native_id |  |  |
| `Display name` | The member's display name from their GitHub profile. | display_name |  |  |
| `Two-factor authentication enabled` | Whether the member has two-factor authentication turned on. | — |  |  |
| `Membership (public or private)` | Whether the member's membership in the organization is public or private. | — |  |  |
| `Organization owner or member` | Whether the user is an organization owner (full administrative rights) or a regular member. | — | yes | yes |
| `saml_name_id` | GHEC only: the SAML NameID from the user's linked SAML identity, typically the user's email address. | — |  |  |
| `GitHub com verified domain emails` | GHEC only: email addresses for the user on the organization's verified domains. | email |  |  |

Sources:

- https://docs.github.com/en/organizations/managing-membership-in-your-organization/exporting-member-information-for-your-organization
- https://raw.githubusercontent.com/github/docs/main/content/organizations/managing-membership-in-your-organization/exporting-member-information-for-your-organization.md
- https://github.blog/changelog/2021-10-06-export-organization-members/
- https://www.kyancomply.com/resources/guides/export-github-users
- https://safeguard.sh/resources/blog/export-github-member-list-for-access-review-evidence

---

## GitLab (`gitlab`)

- **Export**: User permissions CSV export (Admin > Instance overview > Users > Export permissions as CSV)
- **Format**: `csv`, delimiter `,`
- **Confidence**: verified
- **Docs**: https://docs.gitlab.com/administration/admin_area/
- **Product**: Groups and projects

Notes:

- Produced in the admin UI (instance administrators, GitLab Self-Managed/Dedicated only, Premium/Ultimate): Admin area > Instance overview > Users > 'Export permissions as CSV' button in the upper right; the export covers all active users and is limited to the first 100,000 rows.
- Grain: one row per membership, so a user repeats for each group/project they belong to; includes bot users and service accounts; excludes memberships with the Minimal Access role and users without any membership; user count can differ from billable users.
- Entitlement/privileged flags: 'Access level' carries the GitLab role in each group/project (Project permissions and Group permissions per docs) - it is the user's actual access and is privileged because the role value space includes Owner/Maintainer. 'Path' locates the membership (container path) and 'Type' distinguishes regular users from bot users/service accounts, but neither carries access itself.
- The group-level 'Export members as CSV' (docs.gitlab.com/user/group/manage/#export-members-as-csv; Manage > Members > Export as CSV; Premium/Ultimate; result emailed as an attachment; lists direct and inherited members) does NOT document its CSV column headers - it only mentions 'Max Role' and 'Source' concepts for Minimal Access members - so its columns are not listed here to avoid inventing headers. Column names 'Member/Granted access/Source' from older UI versions are not in current docs.
- Configurability caveats: none documented for either export; no user-id column exists in the documented permission export, so Username (the canonical unique GitLab handle) is used as the identifier.

Columns:

| Column | Description | Maps to | Entitlement | Privileged |
|---|---|---|---|---|
| `Username` | User's unique GitLab username (repeats once per membership row). | native_id |  |  |
| `Email` | User's email address. | email |  |  |
| `Type` | Membership/user type - the export includes bot users and service accounts in addition to regular users. | — |  |  |
| `Path` | Path of the group or project in which the user holds direct membership. | — |  |  |
| `Access level` | The user's access level (role) in the group/project per Project permissions and Group permissions. | — | yes | yes |
| `Date of last activity` | Date of the user's last activity (populated per Users API activity list). | — |  |  |

Sources:

- https://docs.gitlab.com/administration/admin_area/
- https://docs.gitlab.com/user/group/manage/
- https://docs.gitlab.com/user/project/members/

---

## Google Workspace (`google-workspace`)

- **Export**: Download users CSV (Directory > Users > Download users)
- **Format**: `csv`, delimiter `,`
- **Confidence**: verified
- **Docs**: https://knowledge.workspace.google.com/admin/users/advanced/download-a-list-of-users
- **Product**: Admin console

Notes:

- Produced in the Google Admin console: Menu > Directory > Users (requires User management privilege); optionally filter the list or set columns via 'Manage columns'; click 'Download users' at the top; under 'Select columns' choose 'Currently selected columns' (only columns displayed in the Users list) or 'All user info columns and currently selected columns' (all available columns); under 'Select format' choose Google Sheets, Comma-separated values (.csv), or JSON (.json); click Download and pick the file from the Tasks list. Time values in the list are in US/Canada Pacific time (UTC-7) regardless of local time zone.
- Configurable columns: the download is configurable (selected vs all columns). The DEFAULT documented column set is Google's official 'Column reference' for admin-console user CSV files (the 'Add or update multiple users from a CSV file' page): required columns are titled with a [Required] suffix (docs: the columns must be titled 'First Name [Required]', 'Last Name [Required]', 'Email Address [Required]', 'Password [Required]', 'Org Unit Path [Required]'); template-only columns carry an [Upload Only] suffix and never appear in downloaded user lists. The exact header strings of the bulk-downloaded file are not separately enumerated; downloads mirror the user profile attributes / selected columns of this column reference.
- Multi-value behavior (documented): multiple values in one column (e.g. phones, emails) are separated with a comma and no spaces, e.g. username1@example.com,username2@example.com; values containing commas or line breaks are enclosed in double quotes; non-ASCII names require saving the file UTF-8. Bulk CSV limits: 35 MB, 150,000 records per file.
- Group membership is NOT in this export - groups and group members are managed/exported separately in the Admin console (Directory > Groups), so no group entitlement column exists here. There is also no admin-role column; admin role assignments are visible under Admin roles, not in the user CSV.
- Entitlement flags: 'New Licenses [Upload Only]' is flagged is_entitlement because it carries license SKU IDs (license -> access/seat data), but it is an upload-only action column and is absent from downloaded files; hence downloads contain no entitlement columns. 'New Status [Upload Only]' (values Active/Suspended/Archived) is an upload action column, not a status-of-record column, so it is not mapped to is_active.
- 'Work/Home Address' is quoted verbatim from the docs row covering the work and home address columns; 'Recovery Email' and 'Recovery Phone' are quoted verbatim from the docs text.

Columns:

| Column | Description | Maps to | Entitlement | Privileged |
|---|---|---|---|---|
| `First Name [Required]` | The user's first name (up to 60 characters). | first_name |  |  |
| `Last Name [Required]` | The user's last name (up to 60 characters). | last_name |  |  |
| `Email Address [Required]` | The user's sign-in name in username@example.com format - the unique user key; entering it for an existing user turns the row into an update. | native_id |  |  |
| `Password [Required]` | Account password (at least 8 characters; enter **** to leave unchanged); passwords only apply to uploads, not downloads. | — |  |  |
| `Org Unit Path [Required]` | Organizational unit path placing the user, e.g. / for the top-level unit or /Sales or /Students/First Grade. | — |  |  |
| `Password Hash Function [Upload Only]` | Hash function (MD5, SHA-1, or crypt) used for the supplied password value; upload-only. | — |  |  |
| `Recovery Email` | Recovery email address outside the domain, used for login challenges. | — |  |  |
| `Recovery Phone` | Recovery phone in E.164 format (e.g. +16505551212), unique per user, used for login challenges. | — |  |  |
| `Employee ID` | Employee identifier; some login challenges ask users to enter it (numbers, letters, and symbols allowed). | — |  |  |
| `Work/Home Address` | The user's work and home address columns; values with commas or line breaks must be quoted, e.g. "123 Anystreet, Anytown". | location |  |  |
| `New Primary Email [Upload Only]` | New primary email (username) for renaming an existing account; upload-only. | — |  |  |
| `Building ID` | Building identifier for the user's location. | — |  |  |
| `Floor Name` | Floor name for the user's location. | — |  |  |
| `Floor Section` | Floor section for the user's location. | — |  |  |
| `Change Password at Next Sign-In` | Enter TRUE to require a password change at next sign-in; empty or FALSE otherwise. | — |  |  |
| `New Status [Upload Only]` | Target account status when updating existing users: Archived, Suspended, or Active; upload-only action column. | — |  |  |
| `New Licenses [Upload Only]` | Comma-separated license SKU IDs to assign (e.g. 1010020020,1010330002); upload-only license assignment column, up to 200 such users per file. | — | yes |  |

Sources:

- https://knowledge.workspace.google.com/admin/users/advanced/download-a-list-of-users
- https://knowledge.workspace.google.com/admin/users/add-or-update-multiple-users-from-a-csv-file

---

## HubSpot (`hubspot`)

- **Export**: Settings > Users & Teams > Export all users (or Export view)
- **Format**: `csv`, delimiter `,`
- **Confidence**: verified
- **Docs**: https://knowledge.hubspot.com/user-management/export-users
- **Product**: Smart CRM

Notes:

- Produced in-app by a Super admin: Settings > Users & Teams > Actions dropdown > 'Export all users' (or filter users then 'Export view'), choose a file format, then the download link arrives in the notification center and by email — steps and the column list are stated verbatim in the official KB article.
- The KB states a 'File format' dropdown without enumerating its options; CSV is the standard HubSpot export format (community reports confirm CSV), so format is set to csv — if a tenant picks another option, re-check the delimiter.
- Assigned teams is a multi-value column (a user can be on several teams); values are expected as a separated list within the cell, with the Permissions column likewise carrying the user's effective permission scopes.
- is_entitlement=true on Assigned teams, Assigned role and Permissions because these ARE the user's access in HubSpot; is_privileged=true on Assigned role and Permissions because HubSpot roles/permissions include Super Admin, an administrative tier by nature (Super admin rights are required to run this export at all).
- Last login date is informational (recency of authentication), not a status flag — no attribute mapping.
- Fallback/parallel source: the User Provisioning (Settings) API users endpoint exposes id, email, roleId, primaryTeamId, secondaryTeamIds, superAdmin, archived, seatState — usable when API-only ingestion is preferred.

Columns:

| Column | Description | Maps to | Entitlement | Privileged |
|---|---|---|---|---|
| `User ID` | HubSpot's unique numeric identifier for the user (userId, as also returned by the Users API). | native_id |  |  |
| `First name` | The user's first name from their HubSpot profile. | first_name |  |  |
| `Last name` | The user's last name from their HubSpot profile. | last_name |  |  |
| `Email address` | The user's email address, which doubles as their login identity in HubSpot. | email |  |  |
| `Last login date` | Timestamp of the user's most recent login to the HubSpot account. | — |  |  |
| `Assigned teams` | Teams the user belongs to (primary team plus additional teams); team membership carries collaboration/permission scope, making it an entitlement. | — | yes |  |
| `Assigned role` | The permission role assigned to the user (e.g. Super Admin, Sales member) — the user's principal access tier. | — | yes | yes |
| `Permissions` | The user's effective permission scopes/details granted via their role and seat — carries administrative access by nature. | — | yes | yes |

Sources:

- https://knowledge.hubspot.com/user-management/export-users
- https://developers.hubspot.com/docs/api-reference/latest/account/settings/user-provisioning/users/get-user

---

## Microsoft Entra ID (`microsoft-entra-id`)

- **Export**: Users list CSV export (Users > All users > Download users)
- **Format**: `csv`, delimiter `,`
- **Confidence**: verified
- **Docs**: https://learn.microsoft.com/en-us/entra/identity/users/users-bulk-download
- **Product**: Entra ID

Notes:

- Produced in the Microsoft Entra admin center: Identity > Users > All users > Download users (the docs page is titled 'Download a list of users in Azure portal'), then select Start; a CSV listing user profile properties is generated and can be retrieved from the Bulk operation results page. The download reflects any filters applied on the All users list.
- Enhanced preview: 'Download users (Preview)' on the All users command bar supports customizable columns mirroring the User List View selection (Manage columns), and adds 27 exportable attributes verbatim: Assigned licenses, Authorization info, Employee ID, Employee hire date, Employee org data, Employee type, Extension attributes, External user state change date time, Fax number, IM addresses, Last password change date time, Last interactive sign-in date, Last non-interactive sign-in date, On-premises SAM account name, On-premises distinguished name, On-premises domain name, On-premises immutable ID, On-premises last sync date time, On-premises provisioning errors, On-premises security identifier, On-premises user principal name, Password policies, Password profile, Preferred data location, Preferred language, Proxy addresses, Sign in sessions valid from date time.
- Chosen as best single user-access export: the users list download is the only org-wide per-user identity+status file; Access-reviews and Access-packages exports are scoped assignment lists, not a per-user directory export. Group memberships are NOT included here - they require the separate 'Bulk download group members' CSV (Users > All users > Bulk operation results / group members download).
- Entitlement/privileged flags: the DEFAULT (non-preview) column set carries no entitlement columns - no roles, licenses, or groups. If an admin customizes the preview export, 'Assigned licenses' and 'Authorization info' become entitlement-bearing columns (license assignment and role assignments); complex properties are exported whole, e.g. downloading 'Last interactive sign-in date' includes the entire signInActivity property.
- The 25 default column names above are the attribute names quoted verbatim from the official docs; these are the CSV headers in the fixed default export.
- userType is Member/Guest; accountEnabled is the sign-in enabled flag used as is_active.

Columns:

| Column | Description | Maps to | Entitlement | Privileged |
|---|---|---|---|---|
| `userPrincipalName` | The user's sign-in user principal name (UPN). | account_name |  |  |
| `displayName` | The full display name of the user as shown in the directory. | display_name |  |  |
| `surname` | The user's family name (last name). | last_name |  |  |
| `mail` | The user's primary SMTP email address (routing address may differ from UPN). | email |  |  |
| `givenName` | The user's given (first) name. | first_name |  |  |
| `objectId` | The immutable unique identifier (object id) of the user object in the tenant. | native_id |  |  |
| `userType` | Member or Guest - whether the account is an organizational member or an external guest. | — |  |  |
| `jobTitle` | The user's job title. | title |  |  |
| `department` | The user's department name. | department |  |  |
| `accountEnabled` | Whether sign-in to the tenant is enabled for the user (true/false). | is_active |  |  |
| `usageLocation` | Two-letter country code used to check license/service availability for the user. | — |  |  |
| `streetAddress` | The user's street address. | — |  |  |
| `state` | The user's state or province. | — |  |  |
| `country` | The user's country/region. | — |  |  |
| `physicalDeliveryOfficeName` | The user's office location. | location |  |  |
| `city` | The user's city. | — |  |  |
| `postalCode` | The user's postal code. | — |  |  |
| `telephoneNumber` | The user's primary business phone number. | — |  |  |
| `mobile` | The user's mobile phone number. | — |  |  |
| `authenticationAlternativePhoneNumber` | Alternative phone number registered for authentication. | — |  |  |
| `authenticationEmail` | Email address registered for authentication. | — |  |  |
| `alternateEmailAddress` | Alternate (secondary) email address for the user. | — |  |  |
| `ageGroup` | Age group classification of the user. | — |  |  |
| `consentProvidedForMinor` | Whether consent has been provided for a minor. | — |  |  |
| `legalAgeGroupClassification` | Legal age group classification computed for the user. | — |  |  |

Sources:

- https://learn.microsoft.com/en-us/entra/identity/users/users-bulk-download
- https://learn.microsoft.com/en-us/entra/identity/users/groups-bulk-download-members

---

## MongoDB Atlas (`mongodb-atlas`)

- **Export**: MongoDB Cloud users in one organization (GET /api/atlas/v2/orgs/{orgId}/users, flattened to a delimited/JSON file)
- **Format**: `api_only`
- **Confidence**: inferred
- **Docs**: https://www.mongodb.com/docs/api/doc/atlas-admin-api-v2/operation/operation-listorgusers
- **Product**: Atlas

Notes:

- No native CSV/XLSX export exists in Atlas; a file is produced by calling the Atlas Administration API 'Return All MongoDB Cloud Users in One Organization' (GET /api/atlas/v2/orgs/{orgId}/users) with a service-account bearer token or API-key digest auth, paginating (itemsPerPage/pageNum), and flattening results[] to CSV/JSON. Returns 'pending and active' organization users (both ACTIVE and PENDING unless filtered with orgMembershipStatuses).
- Version caveat (verified in MongoDB's official OpenAPI specs): under API version v2-{2025-02-19} the user object (OrgUserResponse) is slim: id, orgMembershipStatus, roles, teamIds, username. Under v2-{2023-01-01} (CloudAppUser) it additionally includes emailAddress, firstName, lastName, mobileNumber, country, createdAt, lastAuth; profile fields can also be fetched per user via the MongoDB Cloud Users endpoints. Documented columns cover the union; drop columns your API version omits. password is a write-only schema field that MongoDB Cloud never returns - never exported.
- Multi-value: roles is an array of role-assignment objects; orgRoles values are the enum strings ORG_OWNER, ORG_GROUP_CREATOR, ORG_BILLING_ADMIN, ORG_BILLING_READ_ONLY, ORG_STREAM_PROCESSING_ADMIN, ORG_READ_ONLY, ORG_MEMBER; project roles live in roles[].groupRoleAssignments[] ({groupId, groupRoles[]}, project-level role names such as GROUP_OWNER). teamIds is an array of team ids. When flattened, join org+project role names and team ids with a separator of choice.
- Entitlement flag: roles carries all organization- and project-level role assignments (e.g., 'Org Owner', 'Project Owner'/GROUP_OWNER), which is the user's access. is_privileged=true because the role set includes ORG_OWNER (organization owner) and the project-level GROUP_OWNER role - rows with owner/admin role values must be treated as privileged.
- orgMembershipStatus is the documented membership status enum: ACTIVE, PENDING, INVITATION_EXPIRED, INVITATION_REJECTED - map is_active = (orgMembershipStatus == 'ACTIVE').
- username is documented as 'Email address that represents the username of the MongoDB Cloud user', so it duplicates emailAddress in the v2023-01-01 view; emailAddress is deprecated in that spec in favor of username. Fields above are quoted verbatim from the official docs/OpenAPI spec; confidence is 'inferred' only because Atlas has no native file export.

Columns:

| Column | Description | Maps to | Entitlement | Privileged |
|---|---|---|---|---|
| `id` | Unique 24-hexadecimal digit string that identifies the MongoDB Cloud user. | native_id |  |  |
| `username` | Email address that represents the username of the MongoDB Cloud user. | — |  |  |
| `emailAddress` | Email address that belongs to the MongoDB Cloud user (present in the v2023-01-01 user object). | email |  |  |
| `firstName` | First or given name that belongs to the MongoDB Cloud user. | first_name |  |  |
| `lastName` | Last name, family name, or surname that belongs to the MongoDB Cloud user. | last_name |  |  |
| `mobileNumber` | Mobile phone number that belongs to the MongoDB Cloud user. | — |  |  |
| `country` | Two ISO 3166-1a2 alphabet characters identifying the MongoDB Cloud user's geographic location. | location |  |  |
| `createdAt` | Date and time when the current account is created (ISO 8601, UTC). | — |  |  |
| `lastAuth` | Date and time when the current account last authenticated (ISO 8601, UTC). | — |  |  |
| `orgMembershipStatus` | Membership status enum: ACTIVE, PENDING, INVITATION_EXPIRED, or INVITATION_REJECTED. | is_active |  |  |
| `roles` | List of the user's role assignments: orgRoles (ORG_OWNER, ORG_GROUP_CREATOR, ORG_BILLING_ADMIN, ORG_BILLING_READ_ONLY, ORG_STREAM_PROCESSING_ADMIN, ORG_READ_ONLY, ORG_MEMBER) and groupRoleAssignments (project-level roles per groupId). | — | yes | yes |
| `teamIds` | List of unique 24-hexadecimal digit strings identifying the teams to which this MongoDB Cloud user belongs. | — |  |  |

Sources:

- https://www.mongodb.com/docs/api/doc/atlas-admin-api-v2/operation/operation-listorgusers
- https://www.mongodb.com/docs/api/doc/atlas-admin-api-v2/operation/operation-listorgusers.md
- https://raw.githubusercontent.com/mongodb/openapi/main/openapi/v2/openapi-2025-02-19.json
- https://raw.githubusercontent.com/mongodb/openapi/main/openapi/v2/openapi-2023-01-01.json

---

## Okta (`okta`)

- **Export**: Users CSV export (Directory > People > More Actions > Export Users)
- **Format**: `csv`, delimiter `,`
- **Confidence**: partial
- **Docs**: https://help.okta.com/en-us/content/topics/reports/access/user-account-report.htm
- **Product**: Okta Platform

Notes:

- Produced in the Admin Console: Directory > People > More Actions > Export Users generates a CSV of org users. Okta does not publish a help page stating this export's exact column list; the officially documented user-list CSV exports are Reports > Reports > Entitlements and Access (User Accounts, Group membership, User app access), each downloaded via a 'CSV Export' button (User Accounts report: 'Use this report to view users with accounts in Okta and their profile information').
- Column behavior (documented indirectly): per Okta's 'Import users from a CSV file' page, the first row of an Okta user CSV 'contains the headers for the attributes that are defined for the current Okta user profile' - i.e. the 31 default base attributes (SCIM-based; Universal Directory docs name firstName, lastName, email verbatim) plus any custom attributes added via Profile Editor. The exported column set is therefore org-specific and configurable; only attribute names quoted verbatim from Okta docs are listed above.
- Entitlement/privileged flags: no group or admin-role column exists in the user CSV, so no entitlement columns are flagged. Group memberships come from the separate Group membership report (CSV Export), and privileged access from the Admin role assignments report (emailed; documented output fields, quoted verbatim: Resource set, Contained resource, Role, Contained permission, Permissions constrained with conditions, Admin, Login, Email, Last login, Is third party admin, Role assigned to, Expires in, Bundle name). The User Accounts report filter fields (Okta user status, Okta username, Primary email, Status change date, User, User fullname) indicate user/status/account-lifecycle data is included, and lifecycle Status values (e.g. STAGED, ACTIVE) are standard on Okta user records.
- Multi-value behavior is not documented for Okta CSV exports; the import doc notes CSV cells need no quoting.
- Confidence is partial because no official page enumerates the People > Export Users column list; ingest logic should derive columns from the org's user profile schema (Profile Editor) rather than a fixed header list.

Columns:

| Column | Description | Maps to | Entitlement | Privileged |
|---|---|---|---|---|
| `login` | Okta username, usually the user's email address; the unique identifier Okta uses to sign users in. | native_id |  |  |
| `firstName` | User's first name; default base attribute of the SCIM-based Okta user profile (only First Name and Last Name base attributes are modifiable). | first_name |  |  |
| `lastName` | User's last name; default base attribute of the Okta user profile. | last_name |  |  |
| `email` | User's primary email address; default base attribute of the Okta user profile. | email |  |  |
| `userType` | User type profile attribute on the default profile (a profile attribute, not a reference to the profile type). | — |  |  |
| `manager` | User's manager attribute retained on the default Employee user profile (often sourced from an HR system). | manager |  |  |
| `costCenter` | User's cost center attribute retained on the default Employee user profile. | — |  |  |
| `employeeID` | Employee identifier attribute named in Okta's Universal Directory documentation for the default profile. | — |  |  |

Sources:

- https://help.okta.com/en-us/content/topics/reports/access/user-account-report.htm
- https://help.okta.com/en-us/content/topics/users-groups-profiles/usgp-import-users-csv.htm
- https://help.okta.com/en-us/content/topics/reports/access/group-membership-report.htm
- https://help.okta.com/en-us/content/topics/reports/access/user-app-access-report.htm
- https://help.okta.com/en-us/content/topics/reports/admin-role-assignments-report.htm
- https://help.okta.com/en-us/content/topics/users-groups-profiles/usgp-view-user-profile.htm
- https://developer.okta.com/docs/concepts/universal-directory/

---

## Oracle EPM Cloud (Oracle Fusion Cloud Enterprise Performance Management) (`oracle-epm`)

- **Export**: Role Assignment Report (Access Control; EPM Automate roleAssignmentReport)
- **Format**: `csv`, delimiter `,`
- **Confidence**: partial
- **Docs**: https://docs.oracle.com/en/cloud/saas/enterprise-performance-management-common/pappm/provisioning_rep_all.html
- **Product**: Enterprise Performance Management Cloud

Notes:

- How produced: EPM web UI - open Access Control, click Role Assignment Report, optionally filter by Users or Roles, then click 'Export to CSV' (only the currently displayed report is exported); headlessly with EPM Automate 'roleAssignmentReport REPORT_NAME.CSV' followed by the downloadFile command; the older provisionReport command (format=classic|simplified, userType=serviceUsers|IDAdmins) is deprecated but produces an equivalent report.
- Multi-value behavior: the CSV uses one row per role assignment, so no multi-value cells; the simplified report matches the Access Control Role Assignment Report, while the classic format additionally lists the granular roles subsumed into the application roles and granular roles assigned directly or through groups; inherited roles with inheritance details are shown in a single row for each user in the on-screen report.
- Scope options: userType=serviceUsers (default, all functional users) or IDAdmins (only users assigned the Identity Domain Administrator role); deactivated users are never included because EPM Cloud treats them as having no application roles.
- Confidence partial: the documentation does not enumerate the CSV header list; 'User Login' and 'Roles' are quoted from the Role Assignment Report documentation (the report is sorted by User Login values and lists granular roles under Roles).
- is_entitlement=true on Roles: its values ARE the user's access - application roles (e.g. Service Administrator, Power User) and granular roles (e.g. Approvals - Assign Ownership); is_privileged=true because the Service Administrator application role, the EPM super-user role required for administration, appears in this column.
- Heritage: the on-premises Shared Services Console provisioning report (Oracle Hyperion EPM System 11.2 documentation) with its 'Show Effective Roles' option (directly assigned vs inherited) and Export to CSV button is the ancestor of this cloud report; for the cloud report, direct-vs-inherited detail is documented only as on-screen inheritance details, not as CSV columns.
- Configurability caveat: generating the report refreshes the user and role information in Access Control; the CSV export from the UI reflects the applied filter, so run it unfiltered (or use EPM Automate) to capture the full population.

Columns:

| Column | Description | Maps to | Entitlement | Privileged |
|---|---|---|---|---|
| `User Login` | Login of the user whose role assignments the report lists; the report is sorted by User Login values and this is the unique user identifier in the file. | native_id |  |  |
| `Roles` | Application role (e.g. Service Administrator, Power User) and granular role (e.g. Approvals - Assign Ownership) assigned to the user, one row per role assignment; classic format also lists granular roles subsumed into application roles. | — | yes | yes |

Sources:

- https://docs.oracle.com/en/cloud/saas/enterprise-performance-management-common/pappm/provisioning_rep_all.html
- https://docs.oracle.com/en/cloud/saas/enterprise-performance-management-common/cepma/epm_auto_role_assignment_report.html
- https://docs.oracle.com/en/cloud/saas/enterprise-performance-management-common/cepma/epm_auto_provision_report.html
- https://docs.oracle.com/en/cloud/saas/account-reconcile-cloud/adarc/admin_security_arcs_role_assign_report.html
- https://docs.oracle.com/en/applications/enterprise-performance-management/11.2/epmsa/provrep.html

---

## Oracle Fusion Cloud Applications (`oracle-fusion`)

- **Export**: User Role Membership Report (Scheduled Process)
- **Format**: `csv`, delimiter `,`
- **Confidence**: verified
- **Docs**: https://docs.oracle.com/en/cloud/saas/applications-common/faser/user-role-membership-report.html
- **Product**: Fusion Cloud Applications

Notes:

- How produced: Scheduled Processes work area - run the 'User Role Membership Report' process; it produces a UserRoleMemberships_processID_CSV.zip file (the report output in CSV format) plus a Diagnostics_processID.zip file.
- Parameters: User Name Begins With, First Name Begins With, Last Name Begins With, Department, Location - any combination; running for all users can take a long time.
- Multi-value behavior: none documented - each row carries one role assignment for the user (user details followed by role memberships), so there are no multi-value separator conventions.
- Column names are quoted verbatim from the documentation's column table. The doc prose also says the user details include 'user status', but the documented column table contains no status column; the table is authoritative here.
- This report does NOT distinguish directly assigned vs inherited roles and has no role-category column; the Security Console itself offers only on-screen drill-down (no bulk export of users and roles).
- For direct-vs-inherited hierarchy data the 'User and Role Access Audit Report' scheduled process is the deeper alternative: it emits CSV zip files whose documented column references include 'Role Name' (only top-of-hierarchy roles in the All roles report), 'Inherited Role Hierarchy' and 'Application Name' (the Product Name parameter maps to the Application Name column); Debug adds the role GUID; Include Descriptions toggles the description column.
- Cross-check route for application-role assignments of Fusion apps: the OCI IAM identity domain 'Export users and groups for Oracle application roles' CSV (Integrated applications > application > Application roles > Export) covers Fusion application roles registered in the domain.
- is_entitlement=true on the three Assigned Role columns because their values are the roles provisioned to the user; Policy Stripe only identifies the policy-store application stripe where the membership exists.
- is_privileged=true on Assigned Role Name and Assigned Role Display Name because these columns carry job roles such as IT Security Manager (required for Security Console access) and other administrative Fusion job roles.
- Configurability caveat: per the doc tip, First Name, Last Name, Department and Location are populated only for users linked to a person/worker record.

Columns:

| Column | Description | Maps to | Entitlement | Privileged |
|---|---|---|---|---|
| `User Name` | User ID assigned to the user; the unique user identifier in the report. | native_id |  |  |
| `First Name` | First name of the user. | first_name |  |  |
| `Last Name` | Last name of the user. | last_name |  |  |
| `LDAP User` | Indicates whether the user exists in the Identity Store. | — |  |  |
| `Department` | Department of the user (from the primary assignment). | department |  |  |
| `Location` | Location of the user (from the primary assignment). | location |  |  |
| `Policy Stripe` | The policy store's application stripe where the user to role membership exists. | — |  |  |
| `Assigned Role Name` | Role code of the role assigned to the user. | — | yes | yes |
| `Assigned Role Display Name` | Role display name of the role assigned to the user. | — | yes | yes |
| `Assigned Role Description` | Description of the role assigned to the user. | — |  |  |

Sources:

- https://docs.oracle.com/en/cloud/saas/applications-common/faser/user-role-membership-report.html
- https://docs.oracle.com/en/cloud/saas/applications-common/faser/overview-of-security-console.html
- https://docs.oracle.com/en/cloud/saas/applications-common/faser/user-and-role-access-audit-report.html
- https://docs.oracle.com/en-us/iaas/Content/Identity/datatransfer/export-users-and-groups-oracle-application-roles.htm

---

## Oracle Cloud Infrastructure (OCI IAM) (`oracle-oci`)

- **Export**: OCI IAM Users + Group Memberships via REST API (no file export)
- **Format**: `api_only`
- **Confidence**: inferred
- **Docs**: https://docs.oracle.com/en-us/iaas/api/#/en/identity/20160918/User/ListUsers
- **Product**: Cloud Infrastructure (OCI) IAM

Notes:

- How produced: the classic OCI Console Identity > Users page has no list-export/CSV action, so ingestion uses the OCI IAM REST API: GET /20160918/users (ListUsers, paginated, compartment = tenancy OCID).
- Groups are the entitlement: memberships are not part of the User object; call GET /20160918/users/{userId}/groups (ListUserGroupMemberships), which returns UserGroupMembership objects (id, compartmentId, groupId, userId, timeCreated, lifecycleState, inactiveStatus), then join groupId to GET /20160918/groups for group names. The canonical 'groups' column below is assembled by the ingestion product from that join, not returned by a single API call.
- Attribute mapping: id (OCID) is the immutable unique identifier (native_id); name is the console login (account_name); lifecycleState (CREATING/ACTIVE/INACTIVE/DELETING/DELETED) drives is_active; the classic IAM User model has no displayName/firstName/lastName fields, so those attributes stay unmapped.
- Field list verified verbatim against the generated SDK model documentation for API version 20160918 (User model constructor/@ConstructorProperties order), which mirrors the ListUsers response payload.
- is_entitlement=true only on the canonical 'groups' column; is_privileged=true on it because tenancy-level administrators hold their access via the 'Administrators' group appearing in that column.
- Alternative for identity-domains tenancies: the Domains console 'Export users' action produces a CSV, but only for profile attributes (User Name, Work Email, Home Email, Primary Email Type, Honorific Prefix, First Name, Middle Name, Last Name, Honorific Suffix, Password) - no access/entitlement data; bulk UserExport/UserImport CSV templates exist (Users.csv) but app-role entitlements require the separate AppRole export.
- Console policies (GET /20160918/policies, attached to compartments) define what groups may do; they are not part of a user export, so user access in OCI = group membership + policy evaluation.
- Configurability caveat: ListUsers returns users of the classic/default IAM scope; users living in non-default identity domains must instead be fetched via the Identity Domains SCIM API (/admin/v1/Users).

Columns:

| Column | Description | Maps to | Entitlement | Privileged |
|---|---|---|---|---|
| `id` | The OCID of the user; immutable unique identifier. | native_id |  |  |
| `compartmentId` | The OCID of the tenancy containing the user. | — |  |  |
| `name` | The login name assigned to the user during creation, unique across the tenancy. | account_name |  |  |
| `description` | Non-unique, changeable description you assign to the user (full name or nickname). | — |  |  |
| `email` | The email address you assign to the user, used for password recovery. | email |  |  |
| `emailVerified` | Whether the email address has been validated. | — |  |  |
| `dbUserName` | DB username of the DB credential for the user. | — |  |  |
| `identityProviderId` | The OCID of the identity provider this federated user belongs to. | — |  |  |
| `externalIdentifier` | Identifier of the user in the identity provider. | — |  |  |
| `timeCreated` | Date and time the user was created, in RFC3339 format. | — |  |  |
| `lifecycleState` | The user's current state (CREATING, ACTIVE, INACTIVE, DELETING, DELETED); values are not quoted verbatim in this file, only the field name. | is_active |  |  |
| `inactiveStatus` | Detailed status code returned only if lifecycleState is INACTIVE. | — |  |  |
| `freeformTags` | Free-form tag key/value map applied to the user resource. | — |  |  |
| `definedTags` | Defined tags map applied to the user resource. | — |  |  |
| `capabilities` | UserCapabilities object listing the credential types the user may use (API keys, auth tokens, console password, etc.). | — |  |  |
| `isMfaActivated` | Flag indicating whether MFA has been activated for the user. | — |  |  |
| `lastSuccessfulLoginTime` | Date and time of the user's most recent successful login, in RFC3339 format. | — |  |  |
| `previousSuccessfulLoginTime` | Date and time of the user's previous successful login, in RFC3339 format. | — |  |  |
| `groups` | Canonical enrichment column assembled by ingestion from GET /users/{userId}/groups joined to GET /groups; group names ARE the user's OCI access (entitlement). | — | yes | yes |

Sources:

- https://docs.oracle.com/en-us/iaas/api/#/en/identity/20160918/User/ListUsers
- https://docs.oracle.com/en-us/iaas/tools/java/latest/com/oracle/bmc/identity/model/User.html
- https://docs.oracle.com/en-us/iaas/tools/java/latest/com/oracle/bmc/identity/model/UserGroupMembership.html
- https://docs.oracle.com/en-us/iaas/Content/Identity/Tasks/managingusers.htm
- https://docs.oracle.com/iaas/Content/Identity/datatransfer/export-users.htm
- https://docs.oracle.com/en-us/iaas/Content/Identity/api-getstarted/BulkImportExport.htm

---

## Oracle Integration Cloud (OIC / Oracle Integration 3) (`oracle-oic`)

- **Export**: Export Users and Groups for Oracle Application Roles (OCI IAM Identity Domains)
- **Format**: `csv`, delimiter `,`
- **Confidence**: partial
- **Docs**: https://docs.oracle.com/en-us/iaas/Content/Identity/datatransfer/export-users-and-groups-oracle-application-roles.htm
- **Product**: Integration Cloud (OIC)

Notes:

- How produced: Oracle Integration has no user store of its own - users, groups and application-role assignments for an OIC instance are managed in the OCI IAM identity domain, and the OIC admin UI has no user-role report/export. The documented export is OCI IAM's 'Export users and groups for Oracle application roles' (Domains > Integrated applications > the Oracle Integration application > Application roles > select role > Export), or the bulk 'Export Application Role Memberships' job (AppRoleExport) described in the identity domains bulk import/export docs.
- Column headers are not enumerated in the doc prose; they are quoted verbatim from Oracle's official bulk CSV template (bulkImportSampleFilesCSV.zip, file AppRoleMembership.csv) which the same documentation page links as the app-role membership format for import/export round-trips.
- Multi-value behavior: none - one row per grantee-role assignment; Grantee Type distinguishes User vs Group (a Group row conveys the role to all of its members).
- Export CSV escaping: any cell value beginning with @ + - = | % is escaped with a leading apostrophe on export (CSV-injection guard); the apostrophe is removed again on import.
- Entitlement Value carries the Oracle Integration service/application roles; current Oracle Integration 3 predefined roles are ServiceAdministrator, ServiceDeveloper, ServiceMonitor, ServiceDeployer, ServiceUser, ServiceInvoker and ServiceViewer; legacy Generation 2 documentation instead used names such as IntegrationDesigner, Monitor and ServiceInvokeUser.
- is_privileged=true on Entitlement Value because its values include ServiceAdministrator, the documented super user who manages and administers all features provisioned in the OIC instance.
- User profile attributes (name, email, active status) live in OCI IAM, not in this export - see the oracle-oci schema; the companion Users.csv template (UserExport job) covers user profiles, not role assignments.
- Configurability caveat: the UI export can target selected application roles or Export All; the AppRoleExport bulk job exports memberships of app roles across all applications in the domain, so scope it by selecting the OIC application when using the UI route. Confidence is partial because the documentation page itself never states the export-file column list.

Columns:

| Column | Description | Maps to | Entitlement | Privileged |
|---|---|---|---|---|
| `Entitlement Value` | Application role name the grantee holds (for Oracle Integration: ServiceAdministrator, ServiceDeveloper, ServiceMonitor, ServiceDeployer, ServiceUser, ServiceInvoker, ServiceViewer). | — | yes | yes |
| `Grantee Name` | Login name of the user (or name of the group) holding the application role; the unique user identifier in this file. | native_id |  |  |
| `Grantee Type` | Whether the grantee is a User or a Group. | — |  |  |

Sources:

- https://docs.oracle.com/en-us/iaas/Content/Identity/datatransfer/export-users-and-groups-oracle-application-roles.htm
- https://docs.oracle.com/en-us/iaas/Content/Identity/api-getstarted/BulkImportExport.htm
- http://www.oracle.com/webfolder/technetwork/tutorials/obe/cloud/idcs/UI_Help_Files/bulkImportSampleFilesCSV.zip
- https://docs.oracle.com/en/cloud/paas/application-integration/oracle-integration-oci/oracle-integration-roles.html

---

## Salesforce (`salesforce`)

- **Export**: SOQL Export (Data Loader / Workbench) — User and PermissionSetAssignment
- **Format**: `csv`, delimiter `,`
- **Confidence**: partial
- **Docs**: https://developer.salesforce.com/docs/platform/dataloader/guide/export-data.html
- **Product**: Sales Cloud / CRM (standard profiles)

Notes:

- Produced by running a SOQL query in Data Loader (Export), Workbench 'Export' (Bulk CSV), or Developer Console Query Editor; official docs and help articles (e.g. article 000387344) show selecting fields such as Id, Username and clicking Finish to write the results to a CSV file.
- CSV header row = the SOQL SELECT list verbatim: plain API field names (e.g. Username, IsActive) and dotted relationship paths (e.g. Profile.Name, Assignee.Username) are written as-is as column headers.
- User access comes from TWO companion exports: a User query (one row per user) and a PermissionSetAssignment query (one row per user-permission-set assignment, joined via Assignee.Username); there is no single multi-value column, entitlements are one-per-row.
- is_entitlement=true on Profile.Name and PermissionSet.Name because those objects ARE the user's access in Salesforce; is_privileged=true because profiles/permission sets bundle permissions and include administrative ones by nature (e.g. System Administrator profile, Modify All Data).
- Column list is administrator-chosen (SOQL SELECT), so no doc fixes it; field names below are standard User/PermissionSetAssignment API names from the official Object Reference. The developer.salesforce.com docs app could not be machine-rendered (JS/consent-gated), so full verbatim field-table verification was not possible — confidence lowered to partial.
- Salesforce Setup has no supported single-click 'Export Users' CSV for access review; Data Loader export is the canonical path.

Columns:

| Column | Description | Maps to | Entitlement | Privileged |
|---|---|---|---|---|
| `Id` | In the User export: the 18-character immutable Salesforce record Id of the user (native unique identifier). | native_id |  |  |
| `Username` | In the User export: the user's login username, typically in email format (e.g. jane@acme.com), unique per org. | account_name |  |  |
| `Email` | In the User export: the user's email address. | email |  |  |
| `FirstName` | In the User export: the user's first name. | first_name |  |  |
| `LastName` | In the User export: the user's last name. | last_name |  |  |
| `IsActive` | In the User export: boolean flag that is true when the user license is enabled/active. | is_active |  |  |
| `Profile.Name` | In the User export (relationship via ProfileId): name of the profile assigned to the user, which bundles the user's baseline permissions — the user's primary entitlement. | — | yes | yes |
| `Id (PermissionSetAssignment)` | In the companion PermissionSetAssignment export: record Id of the assignment row (one row per user-permission-set grant); kept attribute-null because it identifies the grant, not the user. | — |  |  |
| `AssigneeId` | In the PermissionSetAssignment export: Lookup Id of the user (assignee) receiving the permission set. | — |  |  |
| `Assignee.Username` | In the PermissionSetAssignment export: username of the assignee, used to join assignment rows back to the User export. | — |  |  |
| `PermissionSetId` | In the PermissionSetAssignment export: Lookup Id of the assigned permission set (or profile-linked permission set). | — |  |  |
| `PermissionSet.Name` | In the PermissionSetAssignment export: API/developer name of the assigned permission set — an explicit user entitlement (often privileged). | — | yes | yes |
| `PermissionSet.ProfileId` | In the PermissionSetAssignment export: profile Id when the assigned permission set is a profile's generated permission set (used to separate profile-derived from direct grants). | — |  |  |

Sources:

- https://developer.salesforce.com/docs/platform/dataloader/guide/export-data.html
- https://developer.salesforce.com/docs/atlas.en-us.object_reference/object_reference/sforce_api_objects_user.htm
- https://developer.salesforce.com/docs/atlas.en-us.object_reference/object_reference/sforce_api_objects_permissionsetassignment.htm
- https://help.salesforce.com/s/articleView?id=000387344&language=en_US&type=1
- https://help.salesforce.com/s/articleView?id=000387240&language=en_US&type=1

---

## ServiceNow (`servicenow`)

- **Export**: List Export (sys_user and sys_user_has_role) — CSV / Excel (.xlsx)
- **Format**: `csv`, delimiter `,`
- **Confidence**: partial
- **Docs**: https://www.servicenow.com/docs/r/platform-administration/table-administration-and-data-management/export-list-data.html
- **Product**: Now Platform (base system roles)

Notes:

- Produced from any list view: right-click a column header or use the list context menu, then Export > CSV (or Export > Excel (.xlsx)); docs quote these menu items verbatim. There is no fixed 'user report' — the admin opens the Users [sys_user] list (or the Roles related list backed by sys_user_has_role) and exports it.
- CSV headers are the list's column labels; the docs explicitly note list layouts/columns are configurable per table and per admin, so the exact header set is tenant-specific — confidence lowered to partial.
- The official 'User record' page states user records 'consist of a user name, a password, and information relating to the individual, such as contact information, location, and job title', but does not enumerate an export column list; field names below are the standard sys_user/sys_user_has_role dictionary fields exposed on the default form/list.
- Role grants are a separate companion export from sys_user_has_role (one row per user-role assignment; User, Role, Inherited, Granted by columns; see Role Management FAQ KB0965712 for granted_by semantics).
- is_entitlement=true only on Role (the grant that gives the user access); is_privileged=true because ServiceNow roles include administrative ones by nature (admin, security_admin) and role = access.
- Reference columns export the display value (e.g. Manager shows the user's name, not sys_id) unless 'Export all fields' is used; multi-value behavior is one row per record, so role multiplicity lives in the sys_user_has_role file, not inside a cell.

Columns:

| Column | Description | Maps to | Entitlement | Privileged |
|---|---|---|---|---|
| `User name` | sys_user.user_name: the user's login ID (User ID) used to sign in — the native unique identifier. | native_id |  |  |
| `First name` | sys_user.first_name: the user's given name. | first_name |  |  |
| `Last name` | sys_user.last_name: the user's family name. | last_name |  |  |
| `Email` | sys_user.email: the user's primary email address. | email |  |  |
| `Title` | sys_user.title: the user's job title. | title |  |  |
| `Department` | sys_user.department: reference to the user's department (display value). | department |  |  |
| `Manager` | sys_user.manager: reference to the user's manager (display value, typically the manager's name). | manager |  |  |
| `Location` | sys_user.location: reference to the user's physical location (display value). | location |  |  |
| `Active` | sys_user.active: boolean (true/false) indicating whether the user account is active/enabled. | is_active |  |  |
| `User` | sys_user_has_role.user: reference to the user holding the role (display value) — join key for the companion role export. | — |  |  |
| `Role` | sys_user_has_role.role: the role granted to the user (e.g. admin, itil, security_admin) — the user's actual access grant in ServiceNow. | — | yes | yes |
| `Inherited` | sys_user_has_role.inherited: true when the role was granted via group membership rather than directly. | — |  |  |
| `Granted by` | sys_user_has_role.granted_by: the group or delegator through which the role was granted (per Role Management FAQ, populated for delegated/inherited grants). | — |  |  |

Sources:

- https://www.servicenow.com/docs/r/platform-administration/table-administration-and-data-management/export-list-data.html
- https://www.servicenow.com/docs/r/xanadu/platform-administration/user-administration/user.html
- https://support.servicenow.com/kb?id=kb_article_view&sysparm_article=KB0965712

---

## Slack (`slack`)

- **Export**: Member list CSV export (Admin > Manage members > Export full member list)
- **Format**: `csv`, delimiter `,`
- **Confidence**: partial
- **Docs**: https://slack.com/help/articles/4405848563603-Download-a-list-of-members-in-your-workspace
- **Product**: Slack

Notes:

- Produced in the admin UI: desktop client Admin > Manage members > 'Export full member list' at the top of the page; the CSV arrives via a Slack notification when the export is ready. Available to Workspace Owners/Admins and Org Owners/Admins on all plans.
- The official help article does NOT publish the CSV column headers, so no verbatim CSV headers exist; confidence is therefore 'partial'. The columns listed below are the canonical SCIM user attributes from Slack's official SCIM API reference (docs.slack.dev/reference/scim-api/), i.e. the documented user-object fields SCIM provisioning maintains, offered as the closest documented per-user field set for ingestion.
- Multi-value behavior: emails, photos and groups are multi-valued in SCIM (JSON arrays); Slack docs do not define a separator convention for flattening them into a CSV cell, so treat multi-value columns as unparsed lists.
- Entitlement/privileged flags: 'groups' is the only column whose values are access (group memberships synced from the IdP), so it is the sole entitlement column. Slack workspace/org admin roles (Workspace Owner/Admin, Org Owner/Admin) are NOT part of the documented SCIM attribute mapping, so no column can be flagged privileged; admin roles must be obtained elsewhere.
- Configurability caveats: none documented for the member list export. Alternative official ACCESS sources: workspace data export (Admin > Workspace settings > Security > Import/Export data) whose users.json carries is_admin/is_owner/is_bot flags, and SCIM GET /Users for API-based ingestion.
- Attribute mapping caveat: userName is the required unique SCIM identifier used as native_id here; Slack's immutable internal user id (U...) is returned by the SCIM/API user object as 'id' but is not in the profile-mapping table, so no separate column is listed for it.

Columns:

| Column | Description | Maps to | Entitlement | Privileged |
|---|---|---|---|---|
| `userName` | Required unique Slack username/handle for the member (SCIM primary identifier). | native_id |  |  |
| `name.familyName` | Family name inside the SCIM 'name' attribute used to populate the Slack Full Name field. | last_name |  |  |
| `nickName` | Nickname attribute mapped to the Slack Nickname profile field. | — |  |  |
| `displayName` | Display name attribute mapped to the Slack Display Name field (falls back to userName if unset). | display_name |  |  |
| `emails[0]['value']` | Primary email address (first value of the multi-valued emails attribute). | email |  |  |
| `profileUrl` | Profile URL attribute mapped to the Slack Profile URL field. | — |  |  |
| `photos[0]['values']` | Profile photo URL (first value of the multi-valued photos attribute). | — |  |  |
| `groups` | Multi-valued list of IdP groups the user belongs to (Slack Groups profile field). | — | yes |  |
| `title` | Job title attribute mapped to the Slack Title profile field. | title |  |  |
| `timezone` | Timezone attribute mapped to the Slack Timezone profile field. | — |  |  |
| `active` | Boolean determining whether the user's account is active; not shown in the profile but governs account status. | is_active |  |  |
| `profile.startDate` | User start date (ISO 8601) mapped from the SCIM startDate attribute. | — |  |  |

Sources:

- https://slack.com/help/articles/4405848563603-Download-a-list-of-members-in-your-workspace
- https://docs.slack.dev/reference/scim-api/

---

## Snowflake (`snowflake`)

- **Export**: Snowflake users & grants (SNOWFLAKE.ACCOUNT_USAGE.USERS + SHOW GRANTS TO USER, exported from Snowsight as CSV)
- **Format**: `csv`, delimiter `,`
- **Confidence**: verified
- **Docs**: https://docs.snowflake.com/en/sql-reference/account-usage/users
- **Product**: Data Cloud

Notes:

- Produced via SQL: SELECT of the 36 documented columns from SNOWFLAKE.ACCOUNT_USAGE.USERS (WHERE DELETED_ON IS NULL for current users) gives the user file, and SHOW GRANTS TO USER <user_name> (optionally post-processed with the pipe operator / RESULT_SCAN) gives the access file; running either in Snowsight and using the result-grid download produces the CSV the product ingests.
- Multi-value behavior: the users query returns one row per user (all columns single-valued; DEFAULT_SECONDARY_ROLE is just 'ALL' or NULL), while SHOW GRANTS returns one row per grant joined on grantee_name = USERS.NAME; in SHOW GRANTS TO USER output the privilege column is empty for role-membership rows, where name carries the granted role.
- Flag rationale: privilege is entitlement+privileged because its values ARE grants of authority (including OWNERSHIP and MANAGE GRANTS, and role-membership rows granting roles such as ACCOUNTADMIN to the user); name is entitlement but not privileged because it names the object or role granted; DEFAULT_ROLE, DEFAULT_SECONDARY_ROLE and OWNER are session defaults/ownership references, not grants, so left unflagged.
- DISABLED inversion: DISABLED=true means the user account is disabled, preventing login, so is_active is the inverse of DISABLED (active = NOT DISABLED); the column is typed VARIANT in the view.
- Caveats: ACCOUNT_USAGE latency is up to 120 minutes with 365-day retention; LAST_SUCCESS_LOGIN may differ from the last_success_login shown by SHOW USERS; columns not applicable to service users (TYPE=SERVICE) are NULL; SHOW GRANTS only returns objects the calling role can see, granted_by is empty for grants authorized by the SYSTEM role, granted_by_role_type appears only in SHOW GRANTS ON output, and expires_on appears only in SHOW GRANTS TO USER / SHOW GRANTS OF ROLE output.

Columns:

| Column | Description | Maps to | Entitlement | Privileged |
|---|---|---|---|---|
| `USER_ID` | Internal/system-generated identifier for the user (NUMBER). | — |  |  |
| `NAME` | A unique identifier for the user; join key for SHOW GRANTS grantee_name. | native_id |  |  |
| `CREATED_ON` | Date and time (in the UTC time zone) when the user's account was created. | — |  |  |
| `DELETED_ON` | Date and time (in the UTC time zone) when the user's account was deleted. | — |  |  |
| `LOGIN_NAME` | Name that the user enters to log into the system. | account_name |  |  |
| `DISPLAY_NAME` | Name displayed for the user in the Snowflake web interface. | display_name |  |  |
| `FIRST_NAME` | First name of the user. | first_name |  |  |
| `LAST_NAME` | Last name of the user. | last_name |  |  |
| `EMAIL` | Email address for the user. | email |  |  |
| `MUST_CHANGE_PASSWORD` | BOOLEAN; specifies whether the user is forced to change their password on their next login. | — |  |  |
| `HAS_PASSWORD` | BOOLEAN; specifies whether a password was created for the user. | — |  |  |
| `COMMENT` | Comment for the user. | — |  |  |
| `DISABLED` | VARIANT; specifies whether the user account is disabled, preventing the user from logging in; inverted relative to is_active (active = NOT DISABLED). | is_active |  |  |
| `SNOWFLAKE_LOCK` | VARIANT; specifies whether a temporary lock has been placed on the user's account. | — |  |  |
| `DEFAULT_WAREHOUSE` | The virtual warehouse that is active by default for the user's session upon login. | — |  |  |
| `DEFAULT_NAMESPACE` | The namespace (database only, or database and schema) that is active by default for the user's session upon login. | — |  |  |
| `DEFAULT_ROLE` | The role that is active by default for the user's session upon login (a default, not a grant). | — |  |  |
| `EXT_AUTHN_DUO` | BOOLEAN; specifies whether Duo Security (MFA) is enabled for the user. | — |  |  |
| `EXT_AUTHN_UID` | The authorization ID used for Duo Security. | — |  |  |
| `HAS_MFA` | BOOLEAN; specifies whether the user is enrolled for multi-factor authentication. | — |  |  |
| `BYPASS_MFA_UNTIL` | Time until which MFA is temporarily bypassed for the user. | — |  |  |
| `LAST_SUCCESS_LOGIN` | Date and time (in the UTC time zone) when the user last logged in to Snowflake. | — |  |  |
| `EXPIRES_AT` | Date and time when the user's status is set to EXPIRED and the user can no longer log in. | — |  |  |
| `LOCKED_UNTIL_TIME` | Specifies the time until the temporary lock on the user login is cleared. | — |  |  |
| `HAS_RSA_PUBLIC_KEY` | BOOLEAN; specifies whether an RSA public key for key-pair authentication has been set up for the user. | — |  |  |
| `PASSWORD_LAST_SET_TIME` | TIMESTAMP_LTZ; the timestamp on which the last non-null password was set for the user. | — |  |  |
| `OWNER` | Role with the OWNERSHIP privilege on the user object. | — |  |  |
| `DEFAULT_SECONDARY_ROLE` | The default secondary role for the user (that is, ALL) or NULL if not set. | — |  |  |
| `HAS_PAT` | BOOLEAN; if TRUE, a programmatic access token (PAT) has been generated for the user. | — |  |  |
| `HAS_WORKLOAD_IDENTITY` | BOOLEAN; if TRUE, the user is configured to use workload identity federation to authenticate with Snowflake. | — |  |  |
| `TYPE` | Specifies the type of user. | — |  |  |
| `DATABASE_NAME` | When the user TYPE is SNOWFLAKE_SERVICE, specifies the service's database name; otherwise NULL. | — |  |  |
| `DATABASE_ID` | When the user TYPE is SNOWFLAKE_SERVICE, specifies the internal, Snowflake-generated identifier for the service's database; otherwise NULL. | — |  |  |
| `SCHEMA_NAME` | When the user TYPE is SNOWFLAKE_SERVICE, specifies the service's schema name; otherwise NULL. | — |  |  |
| `SCHEMA_ID` | When the user TYPE is SNOWFLAKE_SERVICE, specifies the internal, Snowflake-generated identifier for the service's schema; otherwise NULL. | — |  |  |
| `IS_FROM_ORGANIZATION_USER` | BOOLEAN; if TRUE, the user was imported from an organization user. | — |  |  |
| `created_on` | Timestamp when the grant was created (first column of the SHOW GRANTS example output). | — |  |  |
| `privilege` | The privilege granted (e.g. OWNERSHIP, USAGE); empty for role-membership rows in SHOW GRANTS TO USER output. | — | yes | yes |
| `granted_on` | The object type the privilege is granted on (e.g. DATABASE), or ROLE for role-membership rows. | — |  |  |
| `name` | Name of the object the privilege is granted on, or the granted role name for role-membership rows. | — | yes |  |
| `granted_to` | The grantee type receiving the grant (e.g. ROLE, USER, APPLICATION PACKAGE SHARE). | — |  |  |
| `grantee_name` | Name of the user or role receiving the grant; for SHOW GRANTS TO USER rows this identifies the user. | — |  |  |
| `grant_option` | Whether the grantee can re-grant the privilege; returns FALSE for objects in managed access schemas. | — |  |  |
| `granted_by` | The role that authorized the grant (the grantor); empty when the privilege was granted by the Snowflake SYSTEM role. | — |  |  |
| `granted_by_role_type` | Type of grantor role (ROLE, DATABASE_ROLE, or APPLICATION_ROLE); only appears in SHOW GRANTS ON output. | — |  |  |
| `expires_on` | Expiry time of a temporary grant of a role to a user; last column of SHOW GRANTS TO USER / SHOW GRANTS OF ROLE output, NULL for permanent grants. | — |  |  |

Sources:

- https://docs.snowflake.com/en/sql-reference/account-usage/users
- https://docs.snowflake.com/en/sql-reference/sql/show-grants

---

## Workday (`workday`)

- **Export**: Reports as a Service (RaaS) — custom report as CSV
- **Format**: `csv`, delimiter `,`
- **Confidence**: partial
- **Docs**: https://doc.workday.com/admin-guide/en-us/reporting-and-analytics/custom-reports-and-analytics/reports-as-a-service-raas-/dan1370796320263.html
- **Product**: HCM / Financial Management

Notes:

- Produced by a tenant admin building an advanced custom report in Workday Writer (Report Writer), checking 'Enable as Web Service', then fetching the report's unique RaaS URL; the official admin-guide page (fetched verbatim) lists output options: CSV, GData, JSON, RSS, Simple XML, Workday XML.
- CSV headers are the report's field XML aliases defined by the report author (column names are tenant-defined), so Workday publishes NO fixed user-access column list — confidence partial; the column names below are the canonical field set such a Worker/user-access report exposes.
- Multi-instance report fields can emit multiple rows per worker or joined values depending on the report design; no standard in-cell separator is documented.
- is_entitlement=true only on the Role/role-assignment column (roles and security groups ARE the user's access in Workday); is_privileged=true because Workday roles/security groups grant functional and administrative security by nature (e.g. System Administrator security group).
- Configurability caveats: the tenant admin chooses fields, filters (e.g. Workers on strike / active only), and prompt/rollup behavior; the RaaS namespace format is urn:com.workday.report/Report_Name and does not change when report name or owner changes.
- Access to RaaS output requires an ISU (integration system user) with the report's 'Report/Socialize: view' and web-service permissions, so ingestion credentials must be provisioned per tenant.

Columns:

| Column | Description | Maps to | Entitlement | Privileged |
|---|---|---|---|---|
| `Worker_ID` | Worker ID (Employee ID / Contingent Worker ID): Workday's unique worker identifier — the native user key. | native_id |  |  |
| `User_ID` | User ID / account name of the worker's Workday account (the login identity). | account_name |  |  |
| `Email` | Worker's email address (Business Process email / work email). | email |  |  |
| `Worker` | Worker's full/preferred name as shown in Workday. | display_name |  |  |
| `Position_Title` | The title on the worker's staffed position (job title). | title |  |  |
| `Organization` | The supervisory/primary organization the worker belongs to (department-equivalent). | department |  |  |
| `Location` | The worker's location (work site). | location |  |  |
| `Manager` | The worker's manager (supervisory organization manager). | manager |  |  |
| `Active` | Worker status (e.g. Active / Terminated) indicating whether the worker/account is enabled. | is_active |  |  |
| `Role` | Assigned role / security group(s) for the worker (e.g. from role assignments) — the worker's actual access entitlement in the tenant. | — | yes | yes |

Sources:

- https://doc.workday.com/admin-guide/en-us/reporting-and-analytics/custom-reports-and-analytics/reports-as-a-service-raas-/dan1370796320263.html
- https://docs.oracle.com/en/cloud/paas/application-integration/workday-adapter-user/retrieve-custom-reports-csv-format-using-raas.html
- https://developer.workday.com/documentation/hto1529968349582/ConceptReportsasaServiceRaaS

---

## Zendesk (`zendesk`)

- **Export**: Team member data export (CSV) - Admin Center > People > Team > Team members > Actions > Export team members
- **Format**: `csv`, delimiter `,`
- **Confidence**: verified
- **Docs**: https://support.zendesk.com/hc/en-us/articles/5407034434842-Exporting-team-member-data
- **Product**: Support

Notes:

- Produced in Admin Center: People > Team > Team members, click the Actions menu, select 'Export team members'; Zendesk emails a download link to the CSV when generation completes. Requires admin (or agent in custom role with permission to manage team members). Activating account data exports is NOT required for this export. Note: this export covers team members (staff, agents, admins); end-users are not included. The separate Admin Center > Account > Tools > Reports data export exports users only as JSON (NDJSON) or XML - its CSV export is tickets-only, so it is not the delimited user export.
- Multi-value: the docs state 'Group names are separated by a pipe ( | )' and 'Tag names are separated by a pipe ( | )' - i.e., the Groups and Tags columns are pipe-separated lists. Primary Group is a single default group.
- Entitlement flags: the five product-role columns (Chat role, Explore role, Guide role, Support role, Talk role) carry the user's assigned roles per product and are the access entitlements. Docs note: 'All product roles appear in the export. If your account doesn't have a product or a team member has not been assigned a role in a product, "No role" appears.'
- Privileged flags: each product-role column can carry an admin-tier product role (Support role='Admin' is the account-level administrative role; Chat/Explore/Guide/Talk roles likewise have Admin variants), so all five are flagged is_privileged=true; at ingestion treat rows whose role value is an Admin role as privileged and 'No role' as no product access.
- Suspended column is inverted relative to active status: it 'Displays either TRUE or FALSE depending on whether the team member has been suspended', so is_active = (Suspended == FALSE).
- Configurability caveats: the column list is fixed; custom user fields are NOT part of this export. A custom user field with the field key 'role' makes the export fail (key collides with the system field) - docs say to delete such a field. The Reports data export is account-level, requires the account owner to have enabled data exports via Zendesk Customer Support, and is unavailable on Team plans and in sandboxes.

Columns:

| Column | Description | Maps to | Entitlement | Privileged |
|---|---|---|---|---|
| `ID` | The team member's numeric ID. | native_id |  |  |
| `Name` | The team member's full name. | display_name |  |  |
| `Email` | The team member's email address; may differ from the primary email if that address is unverified or undeliverable. | email |  |  |
| `Suspended` | TRUE or FALSE depending on whether the team member has been suspended (inverted is_active). | is_active |  |  |
| `Date created` | The date when the team member's profile was created. | — |  |  |
| `Last updated` | The date the team member's profile was last updated. | — |  |  |
| `Last sign-in` | The date the team member last signed in. | — |  |  |
| `Time zone` | The time zone in which the team member is located. | — |  |  |
| `Language` | The language set in the team member's profile. | — |  |  |
| `Primary Group` | The team member's default group. | — |  |  |
| `Groups` | A list of all the groups the team member is part of; group names separated by a pipe ( \| ). | — |  |  |
| `Tags` | A list of all tags added to the team member; tag names separated by a pipe ( \| ). | — |  |  |
| `Organization` | The organization to which the team member belongs. | — |  |  |
| `Notes` | Any notes added to the team member's profile. | — |  |  |
| `Details` | Additional details added to the team member's profile (for example, an address). | — |  |  |
| `Chat role` | The team member's assigned role in live chat or messaging; 'No role' if unassigned. | — | yes | yes |
| `Explore role` | The team member's assigned role in Explore; 'No role' if unassigned. | — | yes | yes |
| `Guide role` | The team member's assigned role in Guide; 'No role' if unassigned. | — | yes | yes |
| `Support role` | The team member's assigned role in Support (the system role: Admin/Agent/contributor or custom); 'No role' if unassigned. | — | yes | yes |
| `Talk role` | The team member's assigned role in Talk; 'No role' if unassigned. | — | yes | yes |

Sources:

- https://support.zendesk.com/hc/en-us/articles/5407034434842-Exporting-team-member-data
- https://support.zendesk.com/hc/en-us/articles/4408886165402-Exporting-ticket-user-or-organization-data-from-your-account

---

## Zoom (`zoom`)

- **Export**: Users CSV export (User management > Users > Export > All users in the table)
- **Format**: `csv`, delimiter `,`
- **Confidence**: partial
- **Docs**: https://support.zoom.com/hc/en/article?id=zm_kb&sysparm_article=KB0068315
- **Product**: Workplace

Notes:

- Produced in the admin UI: Zoom web portal > User management > Users > Export > 'All users in the table'; the export captures the users currently displayed, so search filters control scope (use no filter for all users). Requires admin with privilege to edit account settings.
- Confidence is 'partial' because Zoom documents the export procedure but not a raw-export column schema; the columns below are quoted verbatim from the official 'Required CSV format' section, which specifies the exact column set the exported file must conform to when it is edited and re-imported to update users ('This is particularly important when exporting the list of users and utilizing that CSV for uploading to update users'). The docs also say the batch export covers 'all current users, their Zoom license and add-on assignments, their role, and more' - role and user-type columns are not enumerated anywhere.
- Multi-value behavior: Phone Number holds up to 3 numbers comma-separated in 'Label: +<country code><number>' format (e.g. 'Mobile: +1 8887999666, +1 8888999666'); user types (Licensed/Basic) and licenses/features are selected in the import dialog, not stored as separate 'User Type' CSV columns; only 1 user group per user can be applied via CSV import.
- Entitlement/privileged flags: Licenses plus the four add-on columns (Large Meeting, Zoom Webinars, Zoom Revenue Accelerator, Zoom Events) contain the user's license/add-on assignments (e.g. 'Zoom Meetings', 'Zoom Webinars 500') and are entitlements; none carry administrative roles, so no column is privileged. User Groups is an entitlement (group assignment; a non-existent group name auto-creates a group under 5000 groups). Zoom admin roles are managed in Role Management and are not part of this CSV.
- Configurability caveats: 'Depending on the features available on your account, you may have other columns available' per docs, so the effective column set can vary by account/add-ons; Email is the row key (unique identifier) although it is mapped to the email attribute; no user status/enabled column exists in the documented format (deactivation is done via a separate batch flow).

Columns:

| Column | Description | Maps to | Entitlement | Privileged |
|---|---|---|---|---|
| `Email` | User's work email address; required and serves as the row's unique user identifier. | native_id |  |  |
| `First Name` | User's first (given) name. | first_name |  |  |
| `Last Name` | User's last (family) name. | last_name |  |  |
| `Phone Number` | User's external profile phone number(s), up to 3 comma-separated entries in 'Label: +<country code><number>' format. | — |  |  |
| `Department` | User's department. | department |  |  |
| `Manager` | User's manager. | manager |  |  |
| `User Groups` | User group assignment; only one group per user can be applied via CSV, and unknown group names auto-create groups. | — | yes |  |
| `Licenses` | Zoom license assignment for the user (e.g. Zoom Meetings, Unassigned with Zoom Meetings Basic, Zoom Workplace for Education Enterprise Essentials). | — | yes |  |
| `Large Meeting` | Large Meeting add-on assignment (e.g. Large 100, Large 500). | — | yes |  |
| `Zoom Webinars` | Zoom Webinars add-on assignment (e.g. Zoom Webinars 500, Zoom Webinars 1000). | — | yes |  |
| `Zoom Revenue Accelerator` | Zoom Revenue Accelerator add-on assignment. | — | yes |  |
| `Zoom Events` | Zoom Events add-on assignment (e.g. Zoom Events 500). | — | yes |  |
| `Job Title` | User's job title. | title |  |  |
| `Location` | User's location. | location |  |  |
| `Cost Center` | User's cost center. | — |  |  |

Sources:

- https://support.zoom.com/hc/en/article?id=zm_kb&sysparm_article=KB0068315

---
