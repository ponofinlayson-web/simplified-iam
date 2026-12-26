---
name: "Certification campaigns"
summary: "Generate review items, route them to managers, owners or technicians, decide with reasons, complete with a report."
icon: clipboard
area: Govern
screenshot: 53-campaign-detail-queue.png
screenshotAlt: "Campaign review queue"
caption: "Each item is approve or revoke; a revoke needs a reason."
what: "A campaign scopes the review (all sources or a subset), picks a reviewer and a due date, and **generates review items** from live identities and entitlements — the estimate is shown before you commit. Reviewers decide **approve** or **revoke** (a reason is required and recorded), and the campaign completes when the last item is decided, with a CSV report of every decision."
why: "A certification is the control an auditor asks for: named reviewer, dated decisions, reasons for every removal. It has to be easy enough that people actually finish it."
docs:
  - label: "Campaigns"
    href: "https://github.com/ponofinlayson-web/simplified-iam/blob/main/docs/site/governance/campaigns.mdx"
  - label: "Reviewing"
    href: "https://github.com/ponofinlayson-web/simplified-iam/blob/main/docs/site/governance/reviewing.mdx"
  - label: "Completion & overrides"
    href: "https://github.com/ponofinlayson-web/simplified-iam/blob/main/docs/site/governance/completion-overrides.mdx"
---

Items are **locked** when they are about the reviewer themselves — an administrator can approve an override instead, and every override sits in its own table with a reason. Reviewers can **reassign** items to a manager, technician, source owner or another identity. **Routing** decides who receives a revoke: manager, source owner, technician or admin, with per-instance defaults. Campaign health and completion appear on the dashboard.
