---
id: production-ready
question: Is it production ready?
group: Operations
order: 1
---

Honestly: **0.x**. The core loop — sources, correlation, certifications, remediation, requests, email, RBAC and the tamper-evident audit chain — is complete, tested and running, and the screenshot tour shows all of it. What is still ahead is what an enterprise rollout usually demands: SoD policies and risk signals (0.10.0), campaign templates and scheduled reports (0.11.0), and the 1.0.0 hardening pass (Postgres parity, multi-process, secrets encrypted at rest, backup and upgrade tooling).

Plenty of teams run it for real today on a single instance. Treat 1.0.0 as the point at which we will call it production-ready without qualification.
