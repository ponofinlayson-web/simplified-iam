---
name: 'Email and notifications'
summary: 'Thirteen SMTP presets, templates with placeholders, repeating reminders and escalation, a delivery log and an in-app bell.'
icon: mail
area: Run
screenshot: 76-email-delivery-log.png
screenshotAlt: 'Email delivery log'
caption: 'Every message: recipient, subject, template, status and the sent time.'
what: 'One email modal for any provider — **thirteen presets** (Microsoft 365, Google Workspace SMTP relay, SendGrid, Mailgun, Amazon SES and others) pre-fill host, port and encryption; OAuth2 client credentials is supported for Microsoft 365. Message templates have a subject and an intro with placeholders (`{recipient_name}`, `{item_name}`, `{due_date}`, `{pending_count}`, `{link}`…); an unknown placeholder becomes empty, and a line break is refused. A **delivery log** keeps every message with its rendered text.'
why: 'A certification nobody knows about is a certification that does not happen. Reminders are the difference between a campaign that closes and one that sits at 60 % for a month.'
docs:
  - label: 'SMTP settings'
    href: 'https://github.com/ponofinlayson-web/simplified-iam/blob/main/docs/site/email/settings.mdx'
  - label: 'Reminders & escalation'
    href: 'https://github.com/ponofinlayson-web/simplified-iam/blob/main/docs/site/email/policies.mdx'
  - label: 'Delivery log'
    href: 'https://github.com/ponofinlayson-web/simplified-iam/blob/main/docs/site/email/delivery-log.mdx'
---

Policies are per event — repeat every N minutes, hours, days, weeks or months, escalate to another role, choose a template — with strong seeded defaults and a per-campaign or per-profile override. The outbox is pumped by the scheduler, delivery is exactly-once via a compare-and-swap claim, and the in-app bell shows the same notifications with deep links. **Test connection** checks DNS, connect, authenticate and close before you save.
