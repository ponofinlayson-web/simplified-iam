---
name: "Access requests and approvals"
summary: "Request an access profile, approve through a route, fulfil with a checklist — with a self-approval lock and an override table."
icon: route
area: Govern
screenshot: 108-request-drawer.png
screenshotAlt: "Access request drawer"
caption: "Approvals in parallel, fulfilment checklist, comments and timeline."
what: "Users request an **access profile** (a named bundle of entitlements from one source) for themselves or someone else. Approvers are resolved from a route — manager, source owner, technician or admin — and can be a **parallel** set: everyone in a role must approve. The request shows approvals, a fulfilment checklist, comments and a timeline."
why: "Access should be asked for and approved, not added by whoever has the keys. The approval route and the reason are the evidence."
docs:
  - label: "Access requests"
    href: "https://github.com/ponofinlayson-web/simplified-iam/blob/main/docs/site/governance/access-requests.mdx"
  - label: "Access profiles"
    href: "https://github.com/ponofinlayson-web/simplified-iam/blob/main/docs/site/role-catalog/access-profiles.mdx"
---

When the approver is also the requester, the row is **locked**: an administrator decides it through the override table, with a reason, and the decision is audited. Approvers can **reassign** with a reason. Each access profile can override the instance's default approval route and its reminder policy.
