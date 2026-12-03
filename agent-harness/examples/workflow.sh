#!/usr/bin/env sh
# A small end-to-end workflow using cli-anything-platform.
# Requires: pip install -e ".[repl]" and a running backend.
set -eu

PROJECT="${PLATFORM_PROJECT:-2}"
BASE_URL="${TARGET_BASE_URL:-http://127.0.0.1:8840}"

echo "== health =="
cli-anything-platform status --json

echo "== assets =="
cli-anything-platform -p "$PROJECT" project overview --json
cli-anything-platform -p "$PROJECT" requirement list --limit 5 --json
cli-anything-platform -p "$PROJECT" testcase list --kind api --limit 5 --json

echo "== gate =="
cli-anything-platform -p "$PROJECT" quality gate --min-coverage 0.9 --json

echo "== run one case =="
CASE_ID=$(cli-anything-platform -p "$PROJECT" testcase list --kind api --limit 1 --json \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["testcases"][0]["id"])')
cli-anything-platform testcase run "$CASE_ID" --base-url "$BASE_URL" --json

echo "== new defects =="
cli-anything-platform -p "$PROJECT" defect list --status new --limit 5 --json
