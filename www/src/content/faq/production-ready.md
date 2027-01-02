---
id: production-ready
question: Is it production ready?
group: Operations
order: 1
---

Yes — 1.0.0 shipped the hardening pass, and the releases since have filled in the rest. The core loop — sources, correlation, certifications, remediation, requests, email, RBAC and the tamper-evident audit chain — has been complete, tested and running since the 0.x line, and the screenshot tour shows all of it. The enterprise expectations that used to be "still ahead" have all landed: SoD policies and risk signals (0.10.0), campaign templates and scheduled reports (0.11.0), Postgres parity / multi-process / secrets at rest / backup and upgrade (1.0.0), email rules (1.1.0), lifecycle automation (1.2.0), time-bound access (1.3.0), UX and scale (1.4.0), the connector pack (1.5.0), business roles, birthright and role certification (1.6.0), advanced certifications with the
evidence package (1.7.0), and the integrations pack — webhooks, API keys, syslog export,
ServiceNow / Jira sync and ingestion connectors (1.8.0).

Run it on SQLite for a single machine, or on Postgres for a production or multi-process deployment. The remaining honest limits — no SAML, and no write-back to directories — are stated on the security page.
