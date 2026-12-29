#!/usr/bin/env bash
# Create a Simplified-IAM backup under backups/<timestamp>/ with a manifest and checksums.
#
# Works for both databases. For SQLite the copy is a transactionally consistent VACUUM INTO
# snapshot; for Postgres the dump is taken with pg_dump inside the db container. The secret key
# (and SIA_SECRET_KEY) are deliberately NOT part of a backup — see docs/admin-guide.md.
#
# Override the container names with SIA_APP_CONTAINER / SIA_DB_CONTAINER (the worktree sandbox
# uses its own names). Usage: ./scripts/backup.sh
set -euo pipefail

APP="${SIA_APP_CONTAINER:-simplified-iam-app}"
DB="${SIA_DB_CONTAINER:-simplified-iam-db}"
TS="$(date -u +%Y%m%dT%H%M%SZ)"
OUT="backups/${TS}"
TMP="/tmp/sia-backup"

docker() { sudo -n docker "$@"; }

mkdir -p "$OUT"
docker exec "$APP" rm -rf "$TMP" 2>/dev/null || true

DB_URL="$(docker exec "$APP" printenv SIA_DATABASE_URL 2>/dev/null || echo "sqlite+aiosqlite:////app/data/simplified-iam.db")"

# app.backup create writes the SQLite snapshot (VACUUM INTO), the manifest and the checksums; for
# Postgres it writes the manifest/checksums and prints the pg_dump command, which we run here.
docker exec "$APP" /app/.venv/bin/python -m app.backup create --out "$TMP"

if [[ "$DB_URL" == postgres* ]]; then
  docker exec -T "$DB" pg_dump -U sia -d simplified_iam --clean --if-exists > "$OUT/simplified-iam.dump"
fi

docker cp "$APP:$TMP/." "$OUT/"

# Recompute checksums on the host so the pg_dump file (Postgres) is covered too.
( cd "$OUT" && find . -type f ! -name sha256sums.txt -print0 | sort -z | xargs -0 sha256sum > sha256sums.txt )

echo "Backup written to $OUT"
