---
title: 'How to evaluate IGA tools: a shortlist that holds up to an auditor'
description: 'A practical IGA evaluation framework: the four things the tool must do, the criteria that separate suites from self-hosted options, and the questions an auditor will ask.'
pubDate: '2026-12-28'
tags: [iga, identity-governance, access-review]
---

Most IGA shortlists start with a feature matrix and end with a per-identity price. Both matter, but
neither is the thing that decides whether the tool survives contact with an auditor. Start from the
**job** the tool must do, then score it against the criteria that job demands.

## The four things an IGA tool must actually do

1. **Connect** — pull accounts and entitlements from directories, SaaS tenants, files and APIs.
   Read-only is safer and usually enough for governance.
2. **Correlate** — group many accounts into one identity (one person, several accounts), so "who has
   access to what" is a person-shaped answer, not a pile of logins.
3. **Govern** — run access reviews and certifications where a manager confirms or removes access, and
   route requests through approval.
4. **Prove** — keep an audit trail of every change that an auditor can verify, exportable without
   asking the vendor.

If a tool is great at one and silent on another, the gap is a finding waiting to happen.

## The criteria that separate the field

- **Connectors** — which directories and systems, and are they read-only? A governance tool that
  writes to production directories is a different risk profile.
- **Correlation model** — how does it match accounts to people across sources?
- **Certification** — can it run a campaign with a review queue, decisions and reasons?
- **Audit chain** — is the log tamper-evident, and can you export it?
- **Licence model** — per-identity subscription, platform licence, or open source with no
  per-identity fee?
- **Deployment** — SaaS, self-managed appliance, or self-hosted container?

## A scoring sheet you can reuse

| Criterion | What "good" looks like                              |
| --------- | --------------------------------------------------- |
| Connect   | Read-only connectors to your real directories today |
| Correlate | One identity per person, accounts grouped by source |
| Govern    | Campaigns with approvals, decisions and reasons     |
| Prove     | A verifiable, exportable audit chain                |
| Cost      | Predictable, not a per-identity growth surprise     |
| Control   | You can see the data — and ideally the source       |

## Where suites hide cost

Watch for three things: **per-identity pricing** that scales with headcount rather than value,
**implementation weight** that turns a licence into a multi-quarter project, and **data gravity** that
makes leaving expensive. None of it is dishonest — all three are worth pricing in before the demo.

## The self-hosted, open-source option

An open-source IGA (MIT) that runs as one container changes the cost and control columns at once: no
per-identity fee, and the audit chain lives in your database on your infrastructure. You give up a
vendor's operations team and take on upgrades yourself — that is the trade, and it is the right trade
for teams whose audit posture requires them to hold the proof.
