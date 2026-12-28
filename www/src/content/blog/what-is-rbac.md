---
title: 'What is RBAC? Role-based access control, explained'
description: 'Role-based access control in plain terms: roles, permissions, the four RBAC models, how RBAC compares to ABAC, and how it supports least privilege and audit.'
pubDate: '2026-12-28'
tags: [rbac, access-control, security]
---

Role-based access control (RBAC) answers one question: **who is allowed to do what?** Instead of
granting permissions to individual users, you grant them to **roles**, and assign users to roles.
When someone changes jobs, you move the role — not a hundred individual permissions.

## A concrete example

A finance analyst needs to read invoices but not approve payments. An accounts-payable manager needs
both. Instead of assigning "read invoice" and "approve payment" to each person one by one:

- Define a role `analyst` with the `read:invoice` permission.
- Define a role `ap-manager` with `read:invoice` and `approve:payment`.
- Assign each user the role that matches their job.

Onboard a new analyst? Assign one role. Someone becomes a manager? Swap the role. The permissions
never need to be touched per person.

## The pieces

- **Subject** — the user (or service) taking an action.
- **Role** — a named set of permissions tied to a job function.
- **Permission** — the ability to do one thing (read, approve, delete).
- **Session** — an active use of a role; a user may activate a subset of their roles.
- **Role hierarchy** — senior roles inherit junior ones (a manager may do what an analyst does).
- **Separation of duty (SoD)** — rules that stop one person holding two conflicting roles (request a
  payment _and_ approve it).

## The four RBAC models

1. **RBAC0 — flat** — users, roles and permissions, nothing else.
2. **RBAC1 — hierarchical** — roles can inherit from other roles.
3. **RBAC2 — constrained** — separation-of-duty rules limit which roles can combine.
4. **RBAC3 — full** — hierarchical _and_ constrained.

Most real systems land at RBAC2 or RBAC3, because audit and compliance are where constrained RBAC
earns its keep.

## RBAC vs ABAC vs ACL

- **ACL (access control list)** attaches permissions to each object. Simple, but it does not scale to
  "who should have what across the org".
- **RBAC** attaches permissions to roles. It scales with the number of jobs, not the number of users.
- **ABAC (attribute-based access control)** decides at request time from attributes (time, location,
  clearance, department). More flexible, more to maintain.

RBAC and ABAC are not rivals — mature systems often use RBAC for the broad shape and ABAC for
fine-grained, contextual rules.

## Why RBAC matters for least privilege and audit

RBAC is how **least privilege** becomes a repeatable process instead of a good intention: a role
carries the minimum permissions its job needs, and everyone with that role gets exactly that, no
more.

It also makes **access review** tractable. Instead of auditing thousands of per-user permissions, a
reviewer confirms "these people still need the `ap-manager` role". That is the governance loop:
connect accounts, correlate them to identities, review the roles, and keep an audit trail of every
change.

## The pitfalls

- **Role explosion** — one role per edge case until nobody understands them.
- **Permission creep** — permissions added to a role over time and never removed.
- **Orphaned access** — a user who changed jobs but kept the old role.

All three are why governance is not a one-time setup. RBAC defines the model; periodic certification
keeps it honest.
