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

if [ ! -f .env ]; then
  cat <<'ENV' > .env
# Jarvis local configuration
JWT_SECRET=dev-secret
DEFAULT_OWNER_EMAIL=owner@example.com
DEFAULT_OWNER_PASSWORD=owner
VOICE_AUTH_EMAIL=owner@example.com
VOICE_AUTH_PASSWORD=owner
ENV
  echo "Created .env with default credentials."
fi

echo "Starting Jarvis services..."
docker compose up --build -d

echo "Jarvis is starting. UI: http://localhost:3000 | API: http://localhost:8000"

