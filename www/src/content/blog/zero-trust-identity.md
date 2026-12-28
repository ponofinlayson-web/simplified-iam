---
title: 'Zero trust and identity: why access governance is the missing layer'
description: 'Zero trust is never trust, always verify — and identity is its foundation. Why access governance is the layer most zero trust rollouts skip.'
pubDate: '2026-12-28'
tags: [zero-trust, identity-governance, security, access-control]
---

Zero trust is the security model that says: **never trust, always verify**. No user, device or
network gets a free pass just because it is inside the perimeter — every request is authenticated,
authorised and continuously re-evaluated. And the foundation of all of it is **identity**, because in
a world with no perimeter, _who_ is asking is the first thing you check.

## Why identity is the new perimeter

When people worked on the office network, the network was the boundary: inside was trusted, outside
was not. Cloud, SaaS and remote work erased that line. What is left is identity — the one thing that
travels with a user across every app, device and network. So zero trust starts with strong identity:
authentication, multi-factor auth, device posture and least privilege.

## The gap most zero trust rollouts leave open

Zero trust is excellent at the _moment of access_: "this person, on this device, at this risk level,
is allowed in". What it does not answer is the question before and after that moment:

- **Why does this person have this access in the first place?**
- **Do they still need it?**

That is the governance question, and it is the layer zero trust programmes commonly skip. You can
verify every login perfectly and still have a user holding an entitlement they should have lost three
jobs ago. Zero trust verifies the access is _legitimate_; identity governance verifies it is
_justified_.

## Where IGA completes zero trust

Identity governance and administration (IGA) closes the gap on both ends:

- **Before access** — roles and entitlements are granted deliberately, with approval, scoped to the
  job (least privilege).
- **During access** — zero trust does its continuous verification with signals and policies.
- **After access** — periodic access reviews confirm the access is still right, and revocations are
  recorded in an audit trail.

The two are complementary, not competing:

|          | Zero trust                  | Identity governance           |
| -------- | --------------------------- | ----------------------------- |
| Question | Is this request legitimate? | Is this access justified?     |
| Focus    | The moment of access        | The lifetime of access        |
| Levers   | MFA, device posture, policy | Roles, reviews, SoD, audit    |
| Output   | Allow / deny                | Grant, certify, revoke, prove |

## How to fit them together

1. **Start from identity governance** — inventory access, correlate it to people, and get the
   baseline right. Zero trust on top of a messy inventory just polices the mess.
2. **Apply least privilege at both layers** — roles carry the minimum, and zero trust policies
   enforce it per request.
3. **Close the loop with reviews** — the access zero trust lets through is only as good as the last
   access review that justified it.

The organisations that do zero trust well are not the ones with the most policy engines — they are
the ones that can answer, at any moment, **who has what and why**. That answer comes from identity
governance.

Next: [what is identity governance](/blog/what-is-identity-governance) · [what is least
privilege](/blog/what-is-least-privilege) · [ABAC vs RBAC](/blog/abac-vs-rbac).
