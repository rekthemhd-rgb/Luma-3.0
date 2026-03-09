# Self Update Manager

Jarvis ships a Self Update Manager that performs safe deployments with approvals, backups, and rollback handling. The workflow is deliberately strict and executed only after an explicit approval.

## Workflow

1. **Verify clean git state** (or use pre-built images only).
2. **Run tests** (approval-required step).
3. **Build docker images** with a version tag.
4. **Run BackupOrchestrator** (mandatory).
5. **Deploy** via `docker compose pull` and `docker compose up -d`.
6. **Post-deploy health checks** (`/healthz`, `/readyz`, basic smoke).
7. **Rollback on failure** and emit an alert log entry.

## Environment Configuration

- `SELF_UPDATE_TEST_COMMAND` (default: `pytest`)
- `SELF_UPDATE_DOCKER_COMPOSE` (default: `docker compose`)
- `SELF_UPDATE_HEALTH_URL` (default: `http://localhost:8000/healthz`)
- `SELF_UPDATE_READY_URL` (default: `http://localhost:8000/readyz`)
- `SELF_UPDATE_PREVIOUS_VERSION` (optional rollback tag)

Backup orchestration uses:

- `BACKUP_DIR`
- `BACKUP_RETENTION_LIMIT`
- `DATABASE_URL`
- `VAULT_OBJECT_STORE_PATH`

## API + UI

- `POST /self-update/deploy` creates an approval request to deploy.
- `POST /self-update/rollback/{release_id}` creates an approval request to roll back.
- `GET /self-update/releases` lists releases for the UI panel.

Use the **Self Update** panel in the UI for deploy/rollback requests and release visibility.

