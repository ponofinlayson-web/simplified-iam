---
id: postgres
question: Does it need Postgres?
group: Directories and data
order: 1
---

No. **SQLite is the default database** and needs no server; for a few thousand identities it is enough. Postgres is the production database since the 1.0.0 hardening pass (`SIA_DATABASE_URL=postgresql+asyncpg://…`), with the audit chain's compare-and-swap tested under concurrency.

The honest statement: SQLite by default for a single machine, Postgres for a production or multi-process deployment.
