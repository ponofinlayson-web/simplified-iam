---
id: can-it-write-back
question: Can it write back to my directory or SaaS tenant?
group: Operations
order: 2
---

No, and in 1.x that is deliberate. Connectors are read-only: a service account that can bind and search, or an app registration with read-only Graph permissions. When a reviewer revokes access, Simplified-IAM creates a **remediation task** for a technician (or the source owner) with a checklist of what to remove; a later sync confirms the access is gone and marks the task detected.

A governance tool that can write to the directory is a blast radius we do not want in a product you point at production on day one. Provisioning is a possible 2.0.0 behind per-source enablement, dry-run, approval and rollback — not before.
