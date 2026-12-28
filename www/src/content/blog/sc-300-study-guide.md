---
title: 'Microsoft SC-300 study guide: Identity and Access Administrator'
description: 'What to study for the Microsoft SC-300 (Identity and Access Administrator Associate) exam: the domains, the core concepts, and the resources.'
pubDate: '2026-12-28'
tags: [sc-300, entra, certification, identity-management]
---

SC-300 is Microsoft's **Identity and Access Administrator Associate** exam. It certifies that you
can design, implement and operate an identity and access management solution on Microsoft Entra ID
(formerly Azure Active Directory). For IAM and IGA practitioners it is one of the more practical
Microsoft certifications, because the subject matter is the day job: identities, authentication,
access and governance.

## What the SC-300 exam covers

Microsoft groups the exam into a handful of domains. The exact weighting changes over time, so check
the current exam page on Microsoft Learn before you book — but the subject areas are stable:

- **Implement and manage identities** — users, groups, devices, and hybrid identity (Entra Connect).
- **Implement authentication** — passwordless, multi-factor authentication (MFA), conditional access.
- **Implement access management** — roles, role-based access control (RBAC), and app registrations.
- **Govern access** — Entra ID Governance: access reviews, entitlement management, and Privileged
  Identity Management (PIM).

## The concepts to know cold

- **Entra ID vs Active Directory** — Entra ID is cloud identity; AD is on-prem directory. Know how
  they sync and coexist.
- **Authentication vs authorization** — proving who you are versus deciding what you can do.
- **MFA and conditional access** — layering signals (user, device, location, risk) into an access
  decision.
- **RBAC** — roles, role assignments, and the principle of least privilege.
- **Privileged Identity Management (PIM)** — just-in-time, time-bound admin roles with approval.
- **Access reviews and entitlement management** — the governance side: reviewing access on a schedule
  and managing access packages.

## How SC-300 ties to identity governance

The last domain is the one people underestimate. SC-300 is not only an IAM exam — it includes real
identity governance: access reviews, entitlements, and separation of duties through role design. If
you come from the IGA side of the field, that domain is your advantage; if you come from the IAM
side, it is the part to study hardest.

## A study plan that works

1. **Read the official learning path** on Microsoft Learn — it maps one-to-one to the exam domains.
2. **Practise in a tenant** — a free Entra ID tenant is enough to click through users, groups, MFA,
   conditional access and PIM. The exam tests the _doing_, not the memorising.
3. **Learn the governance verbs** — review, certify, remediate, approve. They show up across the
   access-governance domain.
4. **Do practice exams** — not to memorise answers, but to find which domain you are weak in, then go
   back and study that.

## What to study next after SC-300

The certification is about operating identity. To go deeper on the _governance_ half — why access
exists, whether it is still right, and how to prove it — the surrounding concepts are worth knowing:

- [What is RBAC](/blog/what-is-rbac) — the access model behind the roles.
- [What is SCIM provisioning](/blog/what-is-scim-provisioning) — how accounts get created across apps.
- [PIM vs PAM](/blog/pam-vs-pim) — privileged identity versus privileged access management.
