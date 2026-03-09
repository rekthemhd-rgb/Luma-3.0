#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 <patch_id> [test_selector]"
  exit 1
fi

PATCH_ID="$1"
TEST_SELECTOR="${2:-}"
if [[ -n "$TEST_SELECTOR" ]]; then
  TEST_SELECTOR_JSON="\"$TEST_SELECTOR\""
else
  TEST_SELECTOR_JSON="null"
fi

API_URL="${JARVIS_API_URL:-http://localhost:8000}"
TOKEN="${JARVIS_TOKEN:-}"

if [[ -z "$TOKEN" ]]; then
  echo "JARVIS_TOKEN is required"
  exit 1
fi

payload=$(cat <<EOF
{
  "patch_id": "${PATCH_ID}",
  "run_tests": true,
  "test_selector": ${TEST_SELECTOR_JSON},
  "restart_services": true
}
EOF
)

curl -sS \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -X POST "${API_URL}/devops/apply_patch_safe" \
  -d "${payload}"
echo

