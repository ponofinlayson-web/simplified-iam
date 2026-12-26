---
id: postgres
question: Does it need Postgres?
group: Directories and data
order: 1
---

No. **SQLite is the default database** and needs no server; for a few thousand identities it is enough. Postgres is an optional compose profile already (`SIA_DATABASE_URL=postgresql+asyncpg://…`), and the 1.0.0 hardening pass makes Postgres parity — including the audit chain's compare-and-swap under concurrency — a tested, first-class target.

Until then the honest statement is: SQLite by default, Postgres available and being hardened.
