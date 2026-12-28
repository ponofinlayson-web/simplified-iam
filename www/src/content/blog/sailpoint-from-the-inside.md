---
title: 'SailPoint from the inside: is it worth the money?'
description: 'I use SailPoint at my day job: six figures a year for roughly 700 identities, and the provisioning module we paid for never went live. An honest view on value for money.'
pubDate: '2026-12-28'
tags: [sailpoint, iga, identity-governance]
---

I use SailPoint at my day job, and I have the bill to prove it. This is not a competitor teardown — it
is the honest view from inside a real deployment, written for the person who has to sign the renewal
and explain what the money bought.

## The numbers, anonymised

Roughly **700 identities** across **35 applications**. The annual licence runs into **six figures**.
That is the size of the commitment before a single extra feature is configured.

## The provisioning module we paid for — and never used

Here is the part that should bother anyone evaluating IGA. We paid for **provisioning** for four
years. We never turned it on.

It was not a lack of intent. The technical work to set it up — connectors, mappings, lifecycle
rules, testing — was heavy enough that it never climbed the priority list ahead of everything else
already on it. So for four years the licence line item said "provisioning" and the real system did
not provision a thing.

That is the value-for-money gap in one sentence: **six figures a year for about 700 identities, with
zero provisioning actually functional.** We were not paying for capability; we were paying for the
option to do a project we could not get to.

## What SailPoint does well

Let me be fair, because the story above is only half the truth. For the parts we did configure, the
product worked: the certification campaigns ran, the access reviews happened, and the audit coverage
was real. SailPoint earns its place in a complex estate. The criticism is not that it fails — it is
that the distance between "licensed" and "working" is a project, and you pay for the whole distance
from day one.

## The lesson I took from it

That four-year gap changed how I evaluate tools. I now favour things that are narrow and easy to
turn on, whatever the vendor. A feature matrix that looks great on a spreadsheet and never leaves
the spreadsheet is worse than a tool that says "we don't do that yet". I would rather hear "not yet"
than pay four years for a licence and a project I cannot get to.

## What I would tell a team evaluating IGA now

1. **Price the implementation, not just the licence.** The licence is the line item everyone sees;
   the rollout is where the time and money actually go.
2. **List what you will use in year one.** Score a tool against that list, not against the vendor's
   full feature matrix.
3. **Ask "when does this actually turn on?"** A feature you are licensed for but cannot set up is
   not a feature you have.
4. **Ask who holds the audit data — and who can edit it.** Governance only means something if the
   proof lives with you and cannot be quietly changed.
5. **Do not rule out self-hosted, open source.** A self-hosted IGA (MIT) removes the per-identity
   fee and leaves the audit chain on your infrastructure — and a narrow tool you can actually turn
   on beats a broad one you cannot.

## The honest summary

SailPoint is a capable product with a hard value problem for many buyers. If your estate is complex
enough to use most of what it offers, it may be worth the invoice. But if you are six figures in
with the provisioning module still dark, you are not buying capability — you are buying an
unfinished project at enterprise rates. That is the line the renewal conversation should be about.
