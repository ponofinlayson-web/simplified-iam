#!/usr/bin/env bash
# Live LDAP smoke test against a running Simplified-IAM + glauth demo directory.
#
# Expects the stack from `docker compose --profile directory up -d`:
#   * API on http://localhost:8095 (set SIA_BASE_URL to override)
#   * glauth on ldap://localhost:13890 and ldaps://localhost:1636
#   * a fresh dev volume bootstraps admin/admin (override with SIA_SMOKE_USERNAME/PASSWORD)
#
# Usage: ./scripts/live_ldap_smoke.sh
set -euo pipefail

BASE_URL="${SIA_BASE_URL:-http://localhost:8095}"
python3 "$(dirname "$0")/live_ldap_smoke.py" "$BASE_URL"
