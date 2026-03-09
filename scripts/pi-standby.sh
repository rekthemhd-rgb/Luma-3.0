#!/usr/bin/env bash
# Lightweight watcher that keeps a Raspberry Pi in standby until the main
# Jarvis server becomes unreachable. Once the primary server cannot be
# contacted, this script starts the local Jarvis instance.

set -e
cd "$(dirname "$0")/.."

# Load environment variables (e.g. PRIMARY_SERVER_URL)
if [ -f .env ]; then
  set -a
  . ./.env
  set +a
fi

MAIN_URL=${PRIMARY_SERVER_URL:-http://jarvis.local:8000}

while true; do
  if curl -fs "$MAIN_URL/healthz" >/dev/null; then
    # Primary server reachable -> stay idle to save power
    sleep 30
  else
    # Primary unreachable -> start local server
    exec uvicorn server.main:app --host 0.0.0.0 --port 8000
  fi
done

