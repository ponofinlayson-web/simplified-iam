---
title: 'User access review: what it is + a template'
description: 'A user access review (access certification) confirms each person still needs their access. How to run one, the steps, and a template you can copy.'
pubDate: '2026-12-28'
tags: [access-review, iga, compliance, audit]
---

A user access review is a scheduled pass where someone with context — a manager or application owner
— confirms that each person still needs the access they have. It goes by several names: **access
review**, **access certification campaign**, **entitlement review**, or **user access recertification**.
They all mean the same thing: look at who has what, and either keep it or remove it, with a decision
on record.

## Why user access reviews matter

- **Least privilege** — access drifts upward over time; a review is the mechanism that pulls it back.
- **Compliance** — SOX, ISO 27001 and most audit frameworks expect periodic access reviews with
  recorded decisions.
- **Offboarding gaps** — a review catches the access that a leaver or role change should have removed
  but did not.

## Who does what

- **Reviewer** — the manager or application owner who knows whether the access is still needed.
- **Decision** — keep, revoke, or modify, with a reason for anything that changes.
- **Administrator** — runs the campaign, chases stragglers, and turns revokes into tasks.

## How to run a user access review

1. **Scope it** — pick the system, application or set of users under review.
2. **Generate the list** — each user and their access, pulled from the live system, not a spreadsheet
   someone remembers.
3. **Assign reviewers** — route each row to the person who can actually judge it.
4. **Decide** — keep, revoke or modify, with a reason for every revoke.
5. **Act on the results** — turn revokes into remediation tasks and follow up until the change is
   confirmed.
6. **Keep the evidence** — the decision, the reviewer and the date form the audit trail.

## A user access review template

Here is a template you can copy into a spreadsheet or a governance tool. The columns are the minimum
an auditor will ask to see.

| User    | System / app | Access or role  | Reviewer | Decision | Reason          | Date       |
| ------- | ------------ | --------------- | -------- | -------- | --------------- | ---------- |
| j.smith | Finance ERP  | AP Manager      | C. Jones | Keep     | Still in role   | 2026-12-28 |
| a.lee   | Finance ERP  | Approve payment | C. Jones | Revoke   | Left team       | 2026-12-28 |
| r.patel | CRM          | Admin           | M. Diaz  | Modify   | Needs read-only | 2026-12-28 |

And a short checklist for the campaign itself:

- [ ] Every user in scope appears on the list — no one is missed because they were off the source data.
- [ ] Every reviewer is someone who can actually judge the access.
- [ ] Every revoke has a reason and a follow-up task.
- [ ] The full decision log is exportable as evidence.

## What to do with the results

A review that ends in a spreadsheet is a review that did not happen, as far as the auditor is
concerned. The decisions need to become **actions** — revokes turned into tasks that are completed
and verified — and the whole thing recorded. That is the part identity governance automates: the
campaign, the queue, the decision, the remediation task and the audit chain, in one loop.

Next: [SOX compliance access controls](/blog/sox-access-controls) · [what is least
privilege](/blog/what-is-least-privilege) · [how to evaluate IGA tools](/blog/iga-tools-evaluation).
