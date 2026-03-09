#!/usr/bin/env bash
set -euo pipefail

if ! command -v docker >/dev/null 2>&1; then
  echo "Docker is required. Install Docker Desktop or the Docker Engine first." >&2
  exit 1
fi

if ! command -v docker compose >/dev/null 2>&1; then
  echo "Docker Compose v2 is required (docker compose)." >&2
  exit 1
fi

echo "Rebuilding Jarvis services..."
docker compose pull --ignore-pull-failures
sed -n '1,5p' .env >/dev/null 2>&1 || true

docker compose up --build -d

echo "Jarvis updated. UI: http://localhost:3000 | API: http://localhost:8000"

