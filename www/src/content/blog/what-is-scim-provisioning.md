---
title: 'What is SCIM provisioning?'
description: 'SCIM is the standard for creating and removing user accounts across SaaS apps. How it works, why it matters, and how it fits identity governance.'
pubDate: '2026-12-28'
tags: [scim, provisioning, identity-management]
---

SCIM (System for Cross-domain Identity Management) is the standard way one system tells another to
**create, update or deactivate a user account**. When your identity provider says "new starter in
Salesforce", SCIM is the message that makes the Salesforce account appear — without anyone retyping
the details.

## The problem SCIM solves

Without a standard, every app has its own way of creating users: a CSV upload, a vendor API, a
manual form. Provisioning across 35 apps means 35 integrations. SCIM collapses that to one pattern:
a single REST API, with a JSON user object, that apps implement the same way.

## How SCIM works

SCIM defines two things: a **user schema** (the fields — name, email, groups, active flag) and a set
of **operations** over it:

- **Create** — `POST /Users` makes an account.
- **Read / list** — `GET /Users/{id}` and `GET /Users` read them back.
- **Update** — `PATCH /Users/{id}` changes fields (new job title, new team).
- **Deactivate** — setting `active: false` disables the account.

A SCIM server (the app) exposes these; a SCIM client (your identity provider or governance tool)
calls them with the right events.

## Why it matters: joiners, movers, leavers

- **Joiner** — a new hire gets every app account on day one, consistently spelled.
- **Mover** — a promotion changes their groups in one place and it propagates.
- **Leaver** — one deactivation closes the account everywhere, which is where provisioning earns its
  security value: the fastest way to lose a credential is to forget the offboarding.

## SCIM vs SAML

People confuse the two because both show up in SSO. They do different jobs:

- **SAML** (and OIDC) answers "who is this person, right now?" — authentication.
- **SCIM** answers "does this person have an account, and what is in it?" — provisioning.

SAML lets a user in; SCIM is what created the account for them to log into in the first place. A
SaaS app can have SSO without SCIM — but then someone is still making and deleting accounts by hand.

## The honest limitations

SCIM standardises the API, not the fields. Every app still maps SCIM attributes to its own concepts
differently, so "groups" in one app may not mean the same thing as in another. Provisioning also
**writes** to your systems, which is a different risk profile from read-only governance — which is
why a careful tool treats a provisioning change as a reviewed action with an audit trail, not a
silent write.
