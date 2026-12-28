---
title: 'What is least privilege? POLP explained'
description: 'Least privilege (POLP) means giving users only the access they need, for only as long as they need it. How it works, why it matters, and how to apply it.'
pubDate: '2026-12-28'
tags: [least-privilege, access-control, security]
---

The principle of least privilege (POLP) says: give a user **only the access they need to do their
job, and nothing more**. "Need" is the operative word — not "might need later", not "everyone else in
the team has it", not "it is easier to just grant it".

## Why least privilege matters

- **Blast radius** — every permission a user does not need is a permission an attacker can use if that
  account is compromised. Less access means less damage per account.
- **Insider risk** — mistakes and misuse are bounded by what an account can actually reach.
- **Audit** — when a reviewer looks at a user, the question "why do they have this?" should have a
  one-line answer tied to the job. Least privilege makes that answer possible.

## The three parts of least privilege

1. **Minimum scope** — grant the narrowest permission that does the job (read, not edit; one folder,
   not the whole share).
2. **Minimum time** — grant for only as long as needed. Standing access you never use should expire;
   temporary access should have an end date.
3. **Just enough, just in time** — where possible, grant at the moment of need and revoke when the
   need ends, rather than leaving it on permanently.

## How to apply it without drowning

- **Inventory first.** You cannot enforce least privilege against access you cannot see. Pull
  accounts and entitlements from your directories and apps into one place.
- **Use roles, not one-off grants.** Assign permissions to a role that matches a job, then assign
  users to the role. This is where RBAC and least privilege meet: the role carries the minimum its
  job needs, and everyone in the role gets exactly that.
- **Review, then prune.** Run periodic access reviews where a manager confirms or removes access. The
  default answer to "do you still need this?" should be no unless there is a reason.
- **Watch the privileged few.** Admin and service accounts are where least privilege matters most,
  because they are where the damage is largest.

## The mistakes that undo it

- **Copy-paste access** — a new starter gets the same permissions as the person they replaced, errors
  and all.
- **Permission creep** — permissions accumulate over a career and are never removed when roles
  change.
- **Break-glass everywhere** — a standing admin role granted "just in case" defeats the purpose.

Least privilege is not a one-time cleanup; it is a loop. Inventory the access, grant the minimum,
review it on a schedule, and keep the proof. That loop is what identity governance automates — and
it is the difference between a policy on a slide and a posture an auditor can verify.
