---
title: 'ABAC vs RBAC: which access control model fits?'
description: 'RBAC grants access by role; ABAC decides by attributes. The real difference, when each fits, and why most teams use both.'
pubDate: '2026-12-28'
tags: [abac, rbac, access-control]
---

RBAC and ABAC answer the same question — **who is allowed to do what?** — in two different ways.

- **RBAC** attaches permissions to **roles**, and assigns users to roles. Access is a property of the
  job.
- **ABAC** evaluates **attributes** at request time. Access is a property of the situation.

## RBAC, in one line

Define a role `ap-manager` with `approve:payment`. Assign it to a user. Done. RBAC scales with the
number of jobs, which makes it easy to explain and audit: a reviewer confirms "these people still
need the `ap-manager` role".

## ABAC, in one line

A policy says: _allow approve:payment if `role = manager` AND `amount < 50000` AND `time is business
hours` AND `location is on-network`_. The decision is computed for each request from the user, the
resource and the context.

## The difference that matters

|                  | RBAC                    | ABAC                                    |
| ---------------- | ----------------------- | --------------------------------------- |
| Decides by       | Role membership         | Attributes (user, resource, context)    |
| Granularity      | Coarse — the role       | Fine — down to a single request         |
| Policy count     | Grows with roles        | Grows with rules                        |
| Effort to set up | Low                     | High — needs a model and policy authors |
| Effort to audit  | Low — roles are legible | Higher — policies are logic             |
| Best for         | Broad, stable access    | Context-sensitive, fine-grained access  |

## When each fits

- **RBAC** fits when access follows the org chart: everyone with the same job gets the same access,
  and that access changes rarely.
- **ABAC** fits when the _context_ decides: a doctor can see a record only if they are the treating
  clinician, or a transaction is allowed only under a value threshold or during office hours.

ABAC is more powerful and more work. Most teams do not need fine-grained, per-request logic for the
bulk of their access — they need roles, reviewed on a schedule.

## Why most teams use both

The practical answer is a hybrid. RBAC does the heavy lifting for the 90% of access that is stable
and job-shaped; ABAC handles the few high-risk, context-sensitive cases where a role alone is not
enough. A governance tool can express both: roles for the broad shape, and rules for the exceptions
— with every grant and every decision landing in the audit trail either way.
