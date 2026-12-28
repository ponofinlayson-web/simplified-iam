---
title: 'SOX compliance access controls: a practical checklist'
description: 'The access controls SOX auditors actually look for — segregation of duties, access reviews, change control and evidence — with a checklist you can run before the audit.'
pubDate: '2026-12-28'
tags: [sox, compliance, audit, access-control]
---

SOX (the Sarbanes-Oxley Act) is about one thing for IT teams: **proving that the systems touching
financial reporting are under control**. Auditors care less about which tool you use and more about
whether you can show, with evidence, that access is granted deliberately, reviewed regularly and
removed when it should be.

## What SOX asks of you

The two sections that drive IT work:

- **Section 302** — management certifies the controls are effective.
- **Section 404** — an independent assessment of those controls.

Under both, **access controls** are usually the single largest area of findings, because they are
where a control either exists and is provable, or quietly is not.

## The access controls an auditor will ask about

### 1. User access provisioning and deprovisioning

Can you show that accounts are created only when requested and approved, and removed promptly when
someone leaves? The leaver timeline is the classic check: how long between termination and account
deactivation?

### 2. Segregation of duties

Can you show that no single person holds a conflicting pair — request _and_ approve a payment,
change _and_ deploy code, administer _and_ review access?

### 3. Periodic access reviews

Can you show that a manager re-confirmed, on a schedule, that each person still needs their access —
with the decision, the reviewer and the date recorded?

### 4. Privileged access

Can you list who has admin access to financial systems, justify each one, and show it is reviewed
more often than normal access?

### 5. Change management

Can you show that changes to financial systems are requested, approved, tested and logged?

## A pre-audit checklist

Run this before the auditor does:

- [ ] Every active account maps to a current employee or a justified service account.
- [ ] Offboarding removes access within a defined, short window — and you have the timestamps.
- [ ] Access changes carry an approval and a reason.
- [ ] Access reviews run on a schedule, with manager sign-off recorded.
- [ ] Segregation-of-duty conflicts are checked, and any conflict has an explanation or a fix.
- [ ] Privileged accounts are inventoried and reviewed on a tighter cadence.
- [ ] The evidence is exportable — you can hand the auditor a CSV, not a screen share.

## The pattern behind every item

Notice the shape: **grant deliberately, review periodically, remove promptly, and keep proof of all
three**. That loop is exactly what identity governance exists to automate. If your tool can connect
to your systems, run certification campaigns with recorded decisions, and keep an audit chain you
can export, most of the SOX access-control checklist stops being a scramble and becomes a report you
generate.
