---
name: "Audit chain and RBAC"
summary: "Every write in a hash-chained log you can verify in the app; three roles enforced on every route."
icon: lock
area: Prove
screenshot: 56-audit-verify-banner.png
screenshotAlt: "Audit log after Verify chain"
caption: "The banner reports how many entries were checked."
what: "Every mutation appends an audit entry in the same transaction — actor, action, entity, IP, details — with `sha256(prev_hash + canonical_json(entry))`. **Verify chain** recomputes the whole log; export it to CSV. Access is one of three roles — **admin**, **auditor** (read everything), **reviewer** — declared as a dependency on every router, so the RBAC matrix is generated from the code, not from a document."
why: "A governance tool is only useful if you can prove what it did. The chain means a tampered log is detectable, and RBAC means the proof is not editable by whoever it incriminates."
docs:
  - label: "Audit log"
    href: "https://github.com/ponofinlayson-web/simplified-iam/blob/main/docs/site/admin/audit.mdx"
  - label: "Users & roles"
    href: "https://github.com/ponofinlayson-web/simplified-iam/blob/main/docs/site/admin/users-and-roles.mdx"
  - label: "Security hardening"
    href: "https://github.com/ponofinlayson-web/simplified-iam/blob/main/docs/site/admin/security.mdx"
---

The chain head is claimed with a compare-and-swap before insert, so concurrent writers cannot fork it (tested with 25 parallel writers). Secrets are write-only in the API. The **Security** page covers the rest of the posture: httpOnly cookies, SSRF guard, lockout, TLS verification.
