#!/usr/bin/env bash
set -euo pipefail

BACKUP_DIR="${BACKUP_DIR:-/backups}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
DATABASE_URL="${DATABASE_URL:-}"

if [[ -z "${DATABASE_URL}" ]]; then
  echo "DATABASE_URL is required" >&2
  exit 1
fi

mkdir -p "${BACKUP_DIR}"

TIMESTAMP=$(date -u +"%Y%m%dT%H%M%SZ")
BACKUP_FILE="${BACKUP_DIR}/jarvis_${TIMESTAMP}.sql.gz"

pg_dump "${DATABASE_URL}" | gzip > "${BACKUP_FILE}"

find "${BACKUP_DIR}" -type f -name "jarvis_*.sql.gz" -mtime "+${RETENTION_DAYS}" -delete

echo "Backup written to ${BACKUP_FILE}"

