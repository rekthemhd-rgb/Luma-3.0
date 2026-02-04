#!/usr/bin/env bash
set -euo pipefail

BACKUP_ID="${1:-}"

if [[ -z "${BACKUP_ID}" ]]; then
  echo "Usage: $0 <backup_id>" >&2
  exit 1
fi

python -m libs.core.backup_orchestrator restore "${BACKUP_ID}"
