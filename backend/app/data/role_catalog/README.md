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
| `sensitive-actions.json` | — (Entra rule set) | — | own work |

Total: **215 roles**. After the seed, 62 carry `privileged = true`: 21 Entra roles by
`sensitive_action`, 8 Entra roles by `curated`, 33 roles of the other vendors by `vendor_marked`.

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
| `vendor_marked` | the vendor states whether the role is privileged/administrative and publishes no action list to check; the detail quotes the sentence (also for a vendor-stated *false*, e.g. Slack Full Member) | Google, Okta, Slack, and GitHub roles |
| `sensitive_action` | at least one `microsoft.directory` action matches `sensitive-actions.json` | Entra |
| `curated` | no sensitive directory action, but the role grants broad service-wide access; the `rationale` is the vendor sentence | Entra (8 roles, see `docs/decisions.md`) |

**Curated set** (Exchange Administrator, SharePoint Administrator, Intune Administrator, Teams
Administrator, Dynamics 365 Administrator, Power Platform Administrator, Windows 365
Administrator, Domain Name Administrator). The build script refuses to regenerate if a rationale
is no longer a verbatim sentence of the vendor description.

**Tier** (`owner | admin | member | other`): `owner` is the one role that owns the whole tenant
(Global Administrator, Super Admin, Primary Owner, organization owner); `admin` for
administrative roles; `member` for the role every user gets (Slack Full Member, Google Member);
`other` for readers and guests.

## Refresh procedure

1. Download the page:
   `curl -sL -A "Mozilla/5.0" -o /tmp/permissions-reference.html <docs_url>`
2. Regenerate: `python3 scripts/build_entra_catalog.py /tmp/permissions-reference.html`
   (writes `microsoft-entra-id.json` with `privileged: null`; the loader computes the flag).
3. For the other vendors, edit the JSON by hand from the source pages above, bump
   `reviewed_at`, and keep the licence rule.
4. `cd backend && uv run pytest tests/test_role_catalog.py` (data validation), then run the app
   and `POST /api/catalog/reload` to see the diff summary.
