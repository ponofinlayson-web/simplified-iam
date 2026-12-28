---
title: 'SailPoint IdentityIQ vs IdentityNow: the honest difference'
description: 'IdentityIQ is the self-managed suite; IdentityNow is the SaaS tenant. Here is how they actually differ — deployment, customization, upgrades and cost — and how to decide.'
pubDate: '2026-12-28'
tags: [sailpoint, iga]
---

If you are comparing SailPoint to SailPoint, you are usually weighing **IdentityIQ** against
**IdentityNow**. They share the name and the IGA category, but they are different products built for
different operating models.

## The one-line difference

- **IdentityIQ** is the classic, self-managed IGA platform. You (or a partner) install and run it.
  It is deep, configurable and heavy.
- **IdentityNow** is the multi-tenant SaaS version. SailPoint runs it; you configure it through a
  browser. It is faster to start and lighter to operate, but you trade away some control.

Neither is "better" in a vacuum. The right one is the one that matches how your team wants to run
software and how much of the platform you need to own.

## Where they differ

| Dimension     | IdentityIQ                           | IdentityNow                        |
| ------------- | ------------------------------------ | ---------------------------------- |
| Deployment    | Self-managed (on-prem or your cloud) | SaaS tenant                        |
| Customization | Deep — Java, workflows, plugins      | Configuration-driven, more bounded |
| Upgrades      | You plan and run them                | SailPoint ships them               |
| Connectors    | Broad legacy + on-prem depth         | Cloud-first, strong SaaS coverage  |
| Cost model    | Platform + per-identity              | Subscription, per-identity         |
| Audit control | Full — you hold the data             | Vendor holds the tenant            |

## When IdentityIQ fits

Pick IdentityIQ when you have an on-prem-heavy estate, legacy directories, or compliance rules that
need custom workflows. The trade is real: you need people who can run a Java platform, plan upgrades
and keep the stack patched.

## When IdentityNow fits

Pick IdentityNow when you want governance without running the platform — a team with SaaS everywhere,
no appetite for another self-managed system, and a budget that accepts per-identity pricing for the
convenience.

## The third option people miss

The split between "self-managed but heavy" and "SaaS but out of your control" is not the only
geometry. A **self-hosted, open-source IGA** (MIT) sits in between: you run it as one container on
your own infrastructure, so you keep the control and the audit chain — without the appliance weight
or the per-identity licence.

That matters most when an auditor asks **who holds the proof** and **who can edit it**. If the answer
has to be "us, on our own infrastructure", a SaaS tenant and an open-source self-hosted tool both
answer the question — but only one lets you read the source that produced the audit chain.

## The decision, in three questions

1. Do you need deep, custom workflows and on-prem connectors? → IdentityIQ-shaped.
2. Do you want to hand operations to a vendor and pay per identity for it? → IdentityNow-shaped.
3. Do you want control and audit, self-hosted, with no per-identity fee? → look at open-source,
   self-hosted IGA.
