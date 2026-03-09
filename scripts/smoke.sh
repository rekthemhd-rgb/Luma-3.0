#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

API_URL="${API_URL:-http://localhost:8000}"
VOICE_HTTP_URL="${VOICE_HTTP_URL:-http://localhost:7000}"
VISION_HTTP_URL="${VISION_HTTP_URL:-http://localhost:8001}"
UI_URL="${UI_URL:-http://localhost:3000}"
DEVICE_NAME="${DEVICE_NAME:-SmokeDevice}"
SMOKE_OWNER_EMAIL="${SMOKE_OWNER_EMAIL:-smoke-$(date +%s)@example.com}"
SMOKE_OWNER_PASSWORD="${SMOKE_OWNER_PASSWORD:-owner-pass}"

PYTHON_BIN="python"
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  PYTHON_BIN="python3"
fi

check_url() {
  local name="$1"
  local url="$2"
  echo "- ${name}: ${url}"
  curl -sf "${url}" >/dev/null
}

json_get() {
  local key="$1"
  $PYTHON_BIN -c 'import json,sys; key=sys.argv[1]; data=sys.stdin.read().strip();

if not data:
    print("");
    raise SystemExit(0)
try:
    payload=json.loads(data)
    print(payload.get(key, ""))
except Exception:
    print("")' "$key"
}

json_assert_keys() {
  $PYTHON_BIN -c 'import json,sys; payload=json.load(sys.stdin); required=["device_id","user_id","scopes","server_version","build_hash"]; missing=[k for k in required if k not in payload];
if missing: raise SystemExit(f"whoami/device missing keys: {missing}"); print("whoami ok")'
}

json_assert_assistant() {
  $PYTHON_BIN -c 'import json,sys; payload=json.load(sys.stdin); 
if "text" not in payload or "language" not in payload: raise SystemExit("assistant/command response missing text or language"); print("assistant ok")'
}

json_assert_pairing() {
  $PYTHON_BIN -c 'import json,sys; payload=json.load(sys.stdin); 
if "pairing_token" not in payload: raise SystemExit("setup pair_device missing pairing_token"); print("pairing ok")'
}

echo "==> Health checks"
check_url "api" "${API_URL}/healthz"
check_url "voice" "${VOICE_HTTP_URL}/healthz"
check_url "vision" "${VISION_HTTP_URL}/healthz"
check_url "ui" "${UI_URL}/"

echo "==> Setup owner"
SETUP_OWNER_JSON=$(curl -sS -X POST "${API_URL}/setup/complete_step" \
  -H "Content-Type: application/json" \
  -d @- <<EOF
{"step":"create_owner","owner_email":"${SMOKE_OWNER_EMAIL}","owner_password":"${SMOKE_OWNER_PASSWORD}"}
EOF
)

echo "==> Setup pair_device"
SETUP_PAIR_JSON=$(curl -sS -X POST "${API_URL}/setup/complete_step" \
  -H "Content-Type: application/json" \
  -d @- <<EOF
{"step":"pair_device","device_name":"${DEVICE_NAME}","device_type":"phone"}
EOF
)
echo "$SETUP_PAIR_JSON" | json_assert_pairing
PAIRING_TOKEN=$(echo "$SETUP_PAIR_JSON" | json_get pairing_token)
if [ -z "$PAIRING_TOKEN" ]; then
  echo "setup pair_device failed"
  echo "$SETUP_PAIR_JSON"
  exit 1
fi

echo "==> Pair complete"
PAIR_COMPLETE_JSON=$(curl -sS -X POST "${API_URL}/devices/pair/complete" \
  -H "Content-Type: application/json" \
  -d @- <<EOF
{"pairing_token":"${PAIRING_TOKEN}"}
EOF
)
DEVICE_TOKEN=$(echo "$PAIR_COMPLETE_JSON" | json_get device_token)
if [ -z "$DEVICE_TOKEN" ]; then
  echo "pair complete failed"
  echo "$PAIR_COMPLETE_JSON"
  exit 1
fi

echo "==> whoami/device"
WHOAMI_JSON=$(curl -sS -X GET "${API_URL}/whoami/device"   -H "X-Device-Token: ${DEVICE_TOKEN}")
echo "$WHOAMI_JSON" | json_assert_keys

echo "==> assistant command"
ASSISTANT_JSON=$(curl -sS -X POST "${API_URL}/assistant/command"   -H "X-Device-Token: ${DEVICE_TOKEN}"   -H "Content-Type: application/json"   -d '{"text":"Ping","channel":"voice","push_to_talk":true,"language":"de","response_language":"de"}')
echo "$ASSISTANT_JSON" | json_assert_assistant

echo "==> smoke ok"
