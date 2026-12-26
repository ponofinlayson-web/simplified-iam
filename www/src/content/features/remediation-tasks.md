---
name: 'Remediation tasks'
summary: 'A revoke becomes a task with a checklist; a later sync proves the access is gone.'
icon: wrench
area: Govern
screenshot: 92-remediation-page.png
screenshotAlt: 'Remediation tasks page'
caption: 'Tasks by state with the identity, what to remove and the assignee.'
what: "When a reviewer revokes access, Simplified-IAM opens a **remediation task**: what to remove, for whom, in which source, assigned to the route's technician or owner, with a comment timeline and a checklist. A **grant** task is the mirror image — a list of entitlements to place, ticked off as they are done."
why: 'Read-only means somebody has to do the removal. The task makes that somebody explicit and makes the outcome verifiable instead of hoped for.'
docs:
  - label: 'Remediation'
    href: 'https://github.com/ponofinlayson-web/simplified-iam/blob/main/docs/site/governance/remediation.mdx'
---

The assignee marks a removal done by hand, or the next **sync detects** it — the access is no longer in the source, so the task closes as `detected` (a terminal state). Notification policies repeat reminders at a configurable frequency and can escalate. My Tasks lists the open work per person.
