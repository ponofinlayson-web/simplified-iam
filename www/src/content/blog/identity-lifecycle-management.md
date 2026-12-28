---
title: 'Identity lifecycle management: joiner, mover, leaver'
description: 'Identity lifecycle management covers the full journey of an identity: joiner, mover, leaver. The stages, the controls, and how to automate them.'
pubDate: '2026-12-28'
tags: [identity-management, provisioning, iga, lifecycle]
---

Identity lifecycle management is the discipline of managing an identity across its whole journey in
your systems — from the day someone joins, through every role change, to the day they leave. The
industry shorthand is **joiner, mover, leaver (JML)**, and most access problems trace back to one of
those three events being handled by hand, late, or not at all.

## The three events

### Joiner

A new person arrives and needs accounts. The risk is inconsistency: the account is created late, with
the wrong spelling, with too much access, or in some apps but not others. Lifecycle management makes
"onboard" a repeatable, consistent action instead of a scramble.

### Mover

A person changes role, team or department. The risk is **permission creep**: they keep the old
access while gaining the new. Movers are where access quietly accumulates, because nothing forces the
old permissions off. A good lifecycle process says: the move that _grants_ access must also _review
and remove_ what no longer applies.

### Leaver

A person leaves. The risk is the obvious one — an account that outlives the employment — and it is
the highest-risk of the three, because an orphaned account is a credential with no human to notice
it. The leaver timeline (how long between termination and deactivation) is a standard audit check.

## The controls at each stage

| Event  | What must happen                        | The control                         |
| ------ | --------------------------------------- | ----------------------------------- |
| Joiner | Accounts created, correct and on time   | Provisioning from a source of truth |
| Mover  | New access granted, old access reviewed | Access review + least privilege     |
| Leaver | All access removed, quickly, provably   | Deprovisioning with a timestamp     |

## How automation and governance fit

Provisioning (via SCIM or a connector) handles the _creation_ side — making accounts appear and
disappear consistently. But lifecycle management is not only automation: it is also **governance**.
The mover who keeps old access is only caught if someone looks, and that look is an access review.
The leaver who was deprovisioned in nine apps but not the tenth is only caught if the access
inventory is real and current.

So the full lifecycle is two halves:

1. **Automate the join and the leave** — provisioning and deprovisioning, from one source of truth.
2. **Review the middle** — periodic access reviews catch the mover's drift that automation alone does
   not see.

## A lifecycle checklist

- [ ] Every identity maps to a current person or a justified service account.
- [ ] Joiners are provisioned from a single source of truth, not per-app by hand.
- [ ] Role changes trigger a review of the access being left behind.
- [ ] Leavers are deprovisioned everywhere, with a timestamp as evidence.
- [ ] The whole journey — join, move, leave — lands in an audit trail you can export.

Identity lifecycle management is where provisioning and governance meet: automation moves the
accounts, governance proves the access is right at every step between.

Next: [what is SCIM provisioning](/blog/what-is-scim-provisioning) · [user access review
template](/blog/user-access-review-template) · [what is least privilege](/blog/what-is-least-privilege).
