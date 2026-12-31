# SaaS role catalog data

Shipped, versioned data for the built-in SaaS role catalog (Phase F). The catalog is **read at
runtime, never fetched**: the app loads these JSON files from the package, validates them with
Pydantic and seeds them into the database (migration `0006`, then `POST /api/catalog/reload`).
Only the dev script may touch the network, and only when a human runs it.

## Files

| File | Vendor | Roles | Licence |
|---|---|---|---|
| `microsoft-entra-id.json` | Microsoft Entra ID | 142 | `cc-by-4.0` (verbatim) |
| `google-workspace.json` | Google Workspace Admin console | 16 | `summary` |
| `okta.json` | Okta platform | 14 | `summary` |
| `github.json` | GitHub (repository + organization) | 13 | `cc-by-4.0` (verbatim) |
| `slack.json` | Slack | 30 | `summary` |
| `atlassian.json` | Atlassian cloud administration | 6 | `summary` |
| `gitlab.json` | GitLab (groups and projects) | 8 | `summary` |
| `datadog.json` | Datadog | 4 | `summary` |
| `zendesk.json` | Zendesk Support | 6 | `summary` |
| `aws.json` | AWS IAM job functions | 11 | `summary` |
| `oracle-oic.json` | Oracle Integration Cloud (OIC) | 8 | `summary` |
| `oracle-epm.json` | Oracle Enterprise Performance Management Cloud | 4 | `summary` |
| `oracle-oci.json` | Oracle Cloud Infrastructure (OCI) IAM | 12 | `summary` |
| `oracle-fusion.json` | Oracle Fusion Cloud Applications | 19 | `summary` |
| `salesforce.json` | Salesforce (standard profiles) | 9 | `summary` |
| `servicenow.json` | ServiceNow (base system roles) | 12 | `summary` |
| `snowflake.json` | Snowflake Data Cloud | 6 | `summary` |
| `mongodb-atlas.json` | MongoDB Atlas | 10 | `summary` |
| `confluent-cloud.json` | Confluent Cloud | 11 | `summary` |
| `databricks.json` | Databricks | 6 | `summary` |
| `cloudflare.json` | Cloudflare | 11 | `summary` |
| `hubspot.json` | HubSpot | 9 | `summary` |
| `zoom.json` | Zoom Workplace | 4 | `summary` |
| `workday.json` | Workday (security groups) | 8 | `summary` |
| `sensitive-actions.json` | — (Entra rule set) | — | own work |

Total: **379 roles**. After the seed, 117 carry `privileged = true`: 21 Entra roles by
`sensitive_action`, 8 Entra roles by `curated`, 88 roles of the other vendors by
`vendor_marked`. The five F2 vendors, the four Oracle vendors, and the ten SaaS vendors are
disabled by default (`enabled_by_default: false`); see [Per-vendor enablement](#per-vendor-enablement)
for how a tenant turns them on.

## Per-vendor enablement

`enabled_by_default` (optional bool, default `true`) is the value a vendor's `CatalogVendor.enabled`
column takes the first time the loader seeds it. It is only used on **first sight** of a vendor:
a tenant's `PATCH /api/catalog/vendors/{code}` choice is never overwritten by a reload.

## Schema

Top level (`CatalogVendor`):

```
schema_version: 1            # bump when a field is renamed or changes meaning
code                         # stable vendor id, also the primary key ("microsoft-entra-id")
vendor, product              # display names
docs_url                     # the vendor page this file was built from
description_license          # "cc-by-4.0" (verbatim text) | "summary" (our own words)
license_note                 # why, plus attribution
reviewed_at                  # ISO date the source page was read
enabled_by_default           # optional bool (default true): enabled on first seed only
roles: [CatalogRole, ...]
```

Role (`CatalogRole`):

```
key                          # stable across refreshes; Entra: role_template_id, else a slug
name                         # vendor spelling exactly
description                  # vendor text (CC BY) or a <= 2 sentence summary
summary                      # optional short line for list views (currently null)
category                     # Identity | Security | Application | Collaboration | Compliance | Devices | Data | Other
tier                         # owner | admin | member | other
privileged                   # bool, or null for Entra (computed at seed time)
privileged_basis             # vendor_marked | sensitive_action | curated | null
privileged_detail            # the matching action(s) or the vendor sentence
rationale                    # required when basis is "curated"
is_default                   # assigned by default (e.g. GitHub Read, Slack full member)
source_url                   # per-role anchor
attributes                   # e.g. {role_template_id: "..."} or {scope: "repository"}
actions                      # Entra only: the published permission actions
```

## Sourcing

- **Microsoft Entra ID** — <https://learn.microsoft.com/en-us/entra/identity/role-based-access-control/permissions-reference>
  (`ms.date` 2026-11-03). Parsed by `scripts/build_entra_catalog.py`. The page has 146 `<h2>`
  sections; 139 are roles and 7 are not (`In this article`, `All roles`, `Deprecated roles`,
  `Roles not shown in the portal`, `Next steps`, `Feedback`, `Additional resources`). The hidden
  roles section contains three `<h3>` role definitions with their own template ids and actions
  (Microsoft 365 Support Engineer, Modern Commerce Administrator, Modern Commerce User); they are
  roles too, so the file ships **142** roles. Template ids not printed on the page are `null`
  (three hidden roles). Descriptions are the complete prose before the permissions table.
- **Google Workspace** — <https://support.google.com/a/answer/2405986> ("Prebuilt administrator
  roles", read 2026-12-24). Google's help pages carry no Creative Commons licence, so every
  description is a faithful summary with a source link.
- **Okta** — standard admin roles and the permission comparison table at
  <https://help.okta.com/oie/en-us/content/topics/security/administrators-std.htm>, per-role
  pages under `.../security/administrators-<role>.htm` (read 2026-12-24). Summaries only.
- **GitHub** — repository roles from
  <https://docs.github.com/en/organizations/managing-user-access-to-your-organizations-repositories/managing-repository-roles/repository-roles-for-an-organization>,
  organization roles from
  <https://docs.github.com/en/organizations/managing-peoples-access-to-your-organization-with-roles/roles-in-an-organization>.
  GitHub Docs prose is CC BY 4.0 (the `github/docs` repository is "Attribution 4.0
  International"), so descriptions are verbatim.
- **Slack** — <https://slack.com/help/articles/360018112273-Types-of-roles-in-Slack> and
  <https://slack.com/help/articles/201314026-Permissions-by-role-in-Slack> (read 2026-12-24).
  The article 360042446274 named in the brief 404s; the roles live in the two pages above.
  Summaries only.
- **Atlassian** — <https://support.atlassian.com/user-management/docs/what-are-the-different-types-of-admin-roles/>
  ("What are the different types of admin roles?", `dateModified` 2026-11-03). The brief's two
  starting URLs (`security-and-access-policies/docs/understand-atlassian-account-roles/` and
  `organization-administration/docs/organization-roles/`) both return 404; this page is the
  vendor's current role reference (Centralized user management: Organization admin, Unit admin,
  Site admin, User access admin, App admin). Summaries only.
- **GitLab** — <https://docs.gitlab.com/user/permissions/> ("Roles and permissions", read
  2026-12-25, the page prints no last-updated date). The default-roles table lists eight roles
  (Minimal Access, Guest, Planner, Reporter, Security Manager, Developer, Maintainer, Owner).
  Summaries only: GitLab's docs licence could not be confirmed on the page, so no text is quoted.
- **Datadog** — <https://docs.datadoghq.com/account_management/rbac/> ("Access Control",
  `dateModified` 2026-11-13) and the roles section of
  <https://docs.datadoghq.com/account_management/rbac/permissions/>. Three managed roles (Datadog
  Admin / Standard / Read Only Role) plus the custom-role concept; the per-permission table is
  not reproduced. Summaries only.
- **Zendesk** — <https://support.zendesk.com/hc/en-us/articles/4408883763866-Understanding-standard-user-roles-for-Zendesk-Support>
  ("Understanding standard user roles for Zendesk Support", page `dateModified` 2026-03-04,
  API `updated_at` 2026-09-29) and <https://support.zendesk.com/hc/en-us/articles/4408832171034-About-team-member-product-roles-and-access>
  (read 2026-10-20) for Light agent and Contributor. The article `4408886193818` named in the
  brief ("Assigning roles to agents") returns 404 today. Summaries only.
- **AWS** — <https://docs.aws.amazon.com/IAM/latest/UserGuide/access_policies_job-functions.html>
  ("AWS managed policies for job functions", read 2026-12-25; the page prints no date). Replaces
  **Zoom**: `support.zoom.com` could not be read from this environment (checked 2026-12-25). The
  brief's starting URL and the "Using role-based access control" article
  (`/hc/en/articles/4403871397037-…`) answer HTTP 200 but only with a JavaScript shell whose body
  is `Loading…`; the help-center search API (`/api/v2/help_center/…/search.json`) returns 404 and
  the text renderer returns the same shell, so the role list cannot be quoted or summarised
  without inventing it. The brief's first fallback is used instead. The policies are job
  functions rather than roles; each entry maps one managed policy
  (`attributes.aws_managed_policy`) and links to its page section.
- **Oracle Integration Cloud (OIC)** — the "Oracle Integration Roles" and "Oracle Integration
  Service Roles" tables (docs.oracle.com, read 2026-12-31 via the RAGFlow `oracle-oic` corpus).
  Eight predefined service roles (`ServiceAdministrator`, `ServiceDeveloper`, `ServiceMonitor`,
  `ServiceDeployer`, `ServiceUser`, `ServiceInvoker`, `ServiceViewer`, `ServiceEndUser`).
  Summaries only: Oracle's documentation is not published under a Creative Commons licence.
- **Oracle EPM Cloud** — the "Predefined Roles" / "About Application Roles" tables of the
  Profitability and Cost Management admin guide (docs.oracle.com, read 2026-12-31 via the
  RAGFlow `oracle-epm` corpus). Four functional roles (Service Administrator, Power User, User,
  Viewer); the Identity Domain Administrator is an OCI IAM role, not an EPM functional role.
  Summaries only.
- **Oracle Cloud Infrastructure (OCI) IAM** — the "Common Policies" page
  (docs.oracle.com/en-us/iaas/Content/Identity/policiescommon/commonpolicies.htm, read
  2026-12-31 via the RAGFlow `oracle-oci` corpus). OCI IAM is policy-based, not role-based, so
  there is no built-in role list; the file models Oracle's example administrator groups
  (Administrators, HelpDesk, NetworkAdmins, StorageAdmins, SecurityAdmins, DatabaseAdmins, and
  so on) as catalogue roles — our own grouping, labelled in the licence note. Each role's
  `attributes.policy` is the vendor's canonical example policy statement. Summaries only.
- **Oracle Fusion Cloud Applications** — a curated "most common" set from the Fusion security
  reference guides (read 2026-12-31 via the RAGFlow `oracle-fusion` corpus): the cross-product
  abstract roles (Employee, Contingent Worker, Line Manager, Enterprise Resource Planning Self
  Service User), the common implementation and security roles, and the most common job roles for
  Financials, HCM and Procurement. Per-role source links point to the module's Security Reference
  guide (`applications-common/…/oacsm`, `financials/…/oafrm`, `procurement/…/oapcm`) or the HCM
  documentation portal. The full Fusion job-role list is per-product and hundreds of entries
  long; it is out of scope for the shipped catalog (see the expansion brief). Summaries only.
- **Enterprise SaaS vendors** — Salesforce (standard profiles), ServiceNow (base system roles),
  Snowflake (system-defined roles), MongoDB Atlas (organization and project roles), Confluent
  Cloud (predefined RBAC roles), Databricks (admin roles and system groups), Cloudflare
  (account-level roles), HubSpot (user permissions), Zoom (account roles) and Workday (delivered
  security groups). Each file is read from the vendor's own built-in/standard role reference
  pages on 2026-12-31; customer-created custom roles are out of scope. Summaries only: none of
  these vendors publishes its role documentation under a Creative Commons licence.

## Licensing

- Verbatim quotation only from sources whose terms allow it with attribution: **Microsoft Learn**
  (CC BY 4.0) and **GitHub Docs** (CC BY 4.0). Each quoted role keeps its `source_url`.
- Every other vendor gets a summary of at most two sentences plus the source link.
- No secrets and no personal data are stored here.

## The privileged flag

`sensitive-actions.json` implements Microsoft's `unifiedRoleDefinition.isPrivileged` semantics
with a rule list that is visible in the UI:

- `include` — glob patterns (`*` within one path segment, `**` across segments). A role is
  sensitive when at least one of its actions matches.
- `exclude` — patterns that cancel a match, used to drop read-only actions.
- `scope_namespace` — only actions under this namespace are considered (`microsoft.directory`).
- `source_url` — the vendor page that defines privileged roles; the UI links to it next to the
  pattern list.

Microsoft does not publish its own list of sensitive actions; the page marks some *actions*
with a "privileged label" icon and calls some *roles* privileged in prose. The shipped rule set
was checked against the action vocabulary on the page (679 distinct actions, 53 icon-marked) and
against the 34 roles the vendor marks in prose. Materialised at seed time as
`privileged = true`, `privileged_basis = "sensitive_action"` and
`privileged_detail = "matched: <action>; …"`. For Entra the rule set is authoritative even over
the vendor's prose label: Global Reader is labelled "privileged" by Microsoft but holds only
read actions, so it is **not** flagged. The label itself is kept per role in
`attributes.vendor_marked_privileged` and repeated in `privileged_detail` when both agree.

**Bases**, in the order they apply:

| basis | meaning | used by |
|---|---|---|
| `vendor_marked` | the vendor states whether the role is privileged/administrative and publishes no action list to check; the detail quotes the sentence (also for a vendor-stated *false*, e.g. Slack Full Member) | Google, Okta, Slack, GitHub, and Oracle roles |
| `sensitive_action` | at least one `microsoft.directory` action matches `sensitive-actions.json` | Entra |
| `curated` | no sensitive directory action, but the role grants broad service-wide access; the `rationale` is the vendor sentence | Entra (8 roles, see `docs/decisions.md`) |

**Curated set** (Exchange Administrator, SharePoint Administrator, Intune Administrator, Teams
Administrator, Dynamics 365 Administrator, Power Platform Administrator, Windows 365
Administrator, Domain Name Administrator). The build script refuses to regenerate if a rationale
is no longer a verbatim sentence of the vendor description.

**Tier** (`owner | admin | member | other`): `owner` is the one role that owns the whole tenant
(Global Administrator, Super Admin, Primary Owner, organization owner, AWS AdministratorAccess);
`admin` for administrative roles; `member` for the role every user gets (Slack Full Member, Google
Member); `other` for readers and guests.

## Refresh procedure

1. Download the page:
   `curl -sL -A "Mozilla/5.0" -o /tmp/permissions-reference.html <docs_url>`
2. Regenerate: `python3 scripts/build_entra_catalog.py /tmp/permissions-reference.html`
   (writes `microsoft-entra-id.json` with `privileged: null`; the loader computes the flag).
3. For the other vendors, edit the JSON by hand from the source pages above, bump
   `reviewed_at`, and keep the licence rule. Adding a vendor is adding a file: the loader
   discovers every `*.json` in this directory except `sensitive-actions.json`.
4. `cd backend && uv run pytest tests/test_role_catalog.py` (data validation), then run the app
   and `POST /api/catalog/reload` to see the diff summary.
