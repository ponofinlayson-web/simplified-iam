---
title: 'Segregation of duties: what it is, with a matrix template'
description: 'Segregation of duties (SoD) stops one person holding two conflicting permissions. The classic conflicts, how to build a matrix, and a template you can copy.'
pubDate: '2026-12-28'
tags: [sod, compliance, access-control]
---

Segregation of duties (SoD) is the control that stops one person from holding two permissions that
should not live in the same hands. The classic example is money: the person who **requests** a
payment should not be the person who **approves** it, because together those two permissions let one
person pay themselves.

SoD is not about distrusting individuals. It is about making a certain class of fraud or error
require **two people**, which is far harder to hide than one.

## Why SoD matters

- **Fraud prevention** — most financial and access fraud needs two actions (initiate, approve). SoD
  splits them.
- **Error control** — a mistake made by one person is caught by the second pair of eyes the process
  forces.
- **Compliance** — SOX, ISO 27001 and most audit frameworks expect SoD conflicts to be identified and
  managed, not left to chance.

## The classic conflicts

| One person should not be able to...     | ...because it enables        |
| --------------------------------------- | ---------------------------- |
| Request and approve the same payment    | Paying themselves            |
| Create and approve a vendor             | Paying a fake vendor         |
| Request and approve access              | Granting their own access    |
| Change code and deploy it               | Shipping unreviewed changes  |
| Manage an account and review its access | Hiding their own permissions |

## How to build an SoD matrix

1. **List the sensitive duties** in each system — create, approve, review, administer.
2. **Mark the pairs that conflict** — the ones that must never sit with one person.
3. **Map them to roles and permissions** — so a conflict is detectable from the access data, not from
   a document.
4. **Check on a schedule** — new access, role changes and onboarding should be tested against the
   matrix automatically.

## A matrix template you can copy

The rows are one side of the conflict; the columns are the other. An **X** marks a pair that must be
separated.

| Duty       | Create | Approve | Review | Administer |
| ---------- | ------ | ------- | ------ | ---------- |
| Create     | —      | X       | X      | X          |
| Approve    | X      | —       | X      | X          |
| Review     | X      | X       | —      | X          |
| Administer | X      | X       | X      | —          |

In a finance context the columns might be "Request payment", "Approve payment", "Reconcile",
"Maintain vendor". Fill the same grid with your own duties; any **X** is a conflict to detect.

## How governance enforces it

An SoD matrix only works if someone checks it against reality. That is exactly the loop identity
governance automates: connect your accounts and entitlements, correlate them to identities, and
detect when one identity holds a conflicting pair. The finding becomes a review item, the removal
becomes a task, and the whole thing lands in an audit trail you can prove.
