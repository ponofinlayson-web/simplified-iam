---
id: how-do-updates-work
question: How do updates work?
group: Operations
order: 0
---

You pull the new image and run `docker compose up -d --build` again. Database migrations run automatically at boot (Alembic, inside the container), so there is no manual migration step. `GET /api/health` reports the running version and the Settings page shows the same number.

Back up the data volume first — the docs have a [backup and restore](https://github.com/ponofinlayson-web/simplified-iam/blob/main/docs/site/getting-started/backup.mdx) page — and read the [changelog](/changelog) for the releases you are jumping over. If you started the stack with compose overlays, pass the same `-f` files when you recreate the container.
