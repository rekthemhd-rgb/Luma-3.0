#!/usr/bin/env bash
# Sync environment and bootstrap on Raspberry Pi to mirror a main Jarvis server
set -e
cd "$(dirname "$0")/.."
MAIN_URL=${1:-http://jarvis-server.local:8000}

curl -fsSL "$MAIN_URL/config/env" -o .env

exec bash scripts/bootstrap.sh

