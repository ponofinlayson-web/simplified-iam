---
title: 'What is identity governance and administration (IGA)?'
description: 'Identity governance and administration (IGA) is the practice of knowing who has access to what, deciding if it is still right, and proving it. A plain-English guide.'
pubDate: '2026-12-28'
tags: [iga, identity-governance, access-review]
---

Identity governance and administration (IGA) is the discipline of answering three questions about
access, over and over: **who has access to what, is it still right, and can you prove the decision?**
It is the governance layer on top of identity and access management (IAM) — IAM creates and
authenticates accounts; IGA makes sure the access those accounts hold is correct and auditable.

## What is identity governance, in plain terms?

An identity governance programme does four jobs:

1. **Connect** — pull accounts and entitlements from directories, SaaS tenants, files and APIs into
   one inventory.
2. **Correlate** — group the many accounts one person holds into a single identity, so "who has
   access to what" is a person-shaped answer.
3. **Govern** — run access reviews (access certifications) where a manager confirms or removes
   access, and route requests through approval.
4. **Prove** — keep an audit trail of every change that an auditor can verify and export.

Notice that only one of the four is about _changing_ access. Most of identity governance is about
**seeing access clearly and being able to justify it**.

## Why identity governance matters

- **Compliance** — SOX, ISO 27001, GDPR and most frameworks expect you to show access is granted
  deliberately and reviewed on a schedule. Identity governance is what produces that evidence.
- **Security** — stale, over-broad access is the root of most account-based breaches. Governance is
  how least privilege stops being a slogan and becomes a process.
- **Audit readiness** — the difference between a clean audit and a finding is usually whether you can
  hand over a record of who approved what, when.

## IGA vs IAM: what is the difference?

|         | IAM (identity and access management)   | IGA (identity governance and administration)     |
| ------- | -------------------------------------- | ------------------------------------------------ |
| Answers | Who are you, and can you get in?       | What should you have access to, and is it right? |
| Focus   | Authentication, SSO, MFA, provisioning | Access reviews, roles, SoD, audit                |
| Motion  | Grant access                           | Certify and revoke access                        |
| Tools   | Okta, Entra ID, directories            | SailPoint, Saviynt, Simplified-IAM               |

They overlap, but they are not the same job. A company can have great SSO and still fail an audit
because no one can show _why_ a user still has an entitlement from three jobs ago.

## What to look for in IGA software

- **Connectors** — does it reach your real directories and apps, read-only so it cannot cause harm?
- **Correlation** — does it merge accounts into one identity per person?
- **Access certification** — can it run a campaign with a review queue, decisions and reasons?
- **Audit chain** — is the log tamper-evident and exportable?
- **Licence model** — per-identity subscription, or open source (MIT) with no per-identity fee?
- **Deployment** — SaaS tenant, self-managed appliance, or a self-hosted container you control?

The licence model matters more than most feature comparisons, because a per-identity price scales
with headcount while the value you get often does not.

## Identity governance in practice

The loop is the same in every tool: **connect, correlate, govern, prove**. Ingest the access, tie it
to real people, review it on a schedule, and keep the chain. If a tool does those four and nothing
else, it has covered the core of identity governance — the rest is feature depth you may or may not
need.

Next: [how to evaluate IGA tools](/blog/iga-tools-evaluation) · [what is RBAC](/blog/what-is-rbac) ·
[what is least privilege](/blog/what-is-least-privilege).
