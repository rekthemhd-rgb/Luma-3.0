#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

echo "==> Starting services"
docker compose up -d

if [ -d "apps/api/tests" ]; then
  echo "==> Running API tests"
  PYTEST_TARGETS="${PYTEST_TARGETS:-/app/apps/api/tests/test_health.py /app/apps/api/tests/test_world_state.py}"
  docker compose exec api pytest $PYTEST_TARGETS
fi

if [ -f "pyproject.toml" ]; then
  if docker compose exec api sh -lc "command -v ruff" >/dev/null 2>&1; then
    echo "==> Ruff"
    docker compose exec api ruff check .
  fi
  if docker compose exec api sh -lc "command -v black" >/dev/null 2>&1; then
    echo "==> Black"
    docker compose exec api black --check .
  fi
  if docker compose exec api sh -lc "command -v isort" >/dev/null 2>&1; then
    echo "==> isort"
    docker compose exec api isort --check-only .
  fi
  if docker compose exec api sh -lc "command -v flake8" >/dev/null 2>&1; then
    echo "==> flake8"
    docker compose exec api flake8
  fi
fi

if [ -d "apps/mobile-android" ]; then
  echo "==> Android assembleDebug"
  if command -v java >/dev/null 2>&1 || [ -n "${JAVA_HOME:-}" ]; then
    (cd apps/mobile-android && ./gradlew assembleDebug)
  else
    echo "Skipping Android build: JAVA_HOME not set and java not found"
  fi
fi

echo "verify ok"
