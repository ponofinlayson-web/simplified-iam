#!/usr/bin/env bash
# Restore a Simplified-IAM backup produced by scripts/backup.sh.
#
# A restore is the rollback path for an upgrade: migrations are forward-only, so you restore the
# previous database snapshot rather than downgrading. The secret key is not in the backup, so the
# same SIA_SECRET_KEY (or install secret.key) that created it must still be in place.
#
# Usage: ./scripts/restore.sh backups/<timestamp>
# Override the container names with SIA_APP_CONTAINER / SIA_DB_CONTAINER.
set -euo pipefail

APP="${SIA_APP_CONTAINER:-simplified-iam-app}"
DB="${SIA_DB_CONTAINER:-simplified-iam-db}"
SRC="${1:?usage: restore.sh backups/<timestamp>}"

docker() { sudo -n docker "$@"; }

[ -f "$SRC/manifest.json" ] || { echo "no manifest.json in $SRC" >&2; exit 1; }

DB_KIND="$(python3 -c "import json,sys; print(json.load(open('$SRC/manifest.json'))['database'])")"

if [[ "$DB_KIND" == "postgres" ]]; then
  [ -f "$SRC/simplified-iam.dump" ] || { echo "no simplified-iam.dump in $SRC" >&2; exit 1; }
  echo "Restoring Postgres from $SRC/simplified-iam.dump ..."
  docker exec -T "$DB" psql -U sia -d simplified_iam -v ON_ERROR_STOP=1 < "$SRC/simplified-iam.dump"
else
  DB_FILE="$(find "$SRC" -name 'simplified-iam-*.db' | head -1)"
  [ -n "$DB_FILE" ] || { echo "no simplified-iam-*.db in $SRC" >&2; exit 1; }
  echo "Restoring SQLite from $DB_FILE ..."
  docker cp "$DB_FILE" "$APP":/app/data/simplified-iam.db
  docker exec "$APP" chown sia:sia /app/data/simplified-iam.db 2>/dev/null || true
fi

echo "Restarting the app ..."
docker restart "$APP" >/dev/null

echo "Verifying the audit chain after restore:"
docker exec "$APP" /app/.venv/bin/python -c \
  "import asyncio; from app.db import SessionLocal; from app.core.audit import verify_chain
async def _v():
    async with SessionLocal() as s:
        print(await verify_chain(s))
asyncio.run(_v())"
