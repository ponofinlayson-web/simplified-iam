#!/usr/bin/env sh
# End-to-end smoke test. Usage: scripts/smoke.sh [base_url]
set -eu
exec python3 "$(dirname "$0")/smoke.py" "${1:-http://localhost:8095}"
