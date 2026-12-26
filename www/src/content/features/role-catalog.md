---
name: "SaaS role catalog"
summary: "250 built-in roles across ten vendors, an explainable privileged flag, and tenants enable vendors one click at a time."
icon: book
area: Govern
screenshot: 62-catalog-role-drawer.png
screenshotAlt: "Catalog role drawer"
caption: "Why a role is privileged: the rule, the vendor's marking, or a curated rationale."
what: "A shipped, versioned catalog of the built-in roles of **ten vendors** — Microsoft Entra ID, Google Workspace, Okta, GitHub, Slack, Atlassian, GitLab, Datadog, Zendesk and AWS IAM job functions — **250 roles** with description, category, tier, source link and review date. Five vendors are enabled by default; the rest are one click away, and a disabled vendor is out of every list, KPI and export without a re-sync."
why: "The word admin means something different in every tenant. The catalog gives every entitlement a description and a defensible privileged flag without a consultant's spreadsheet."
docs:
  - label: "Vendors & enablement"
    href: "https://github.com/ponofinlayson-web/simplified-iam/blob/main/docs/site/role-catalog/overview.mdx"
  - label: "Linking"
    href: "https://github.com/ponofinlayson-web/simplified-iam/blob/main/docs/site/role-catalog/linking.mdx"
  - label: "Custom roles"
    href: "https://github.com/ponofinlayson-web/simplified-iam/blob/main/docs/site/role-catalog/custom-roles.mdx"
---

Privilege is **explainable**: a visible include / exclude sensitive-action rule set (Microsoft `isPrivileged` semantics), a vendor-marked basis, or a small curated set with rationales — never a black box. Entitlements link to catalog roles by key, exact name, tenant naming patterns (suggestions only: preview → pending → accept) or by hand; a linked entitlement inherits the privileged flag (never lowered) and a description. Admins add **custom roles** with the same attributes.
