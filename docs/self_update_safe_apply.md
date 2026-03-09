# Safe Apply Pipeline

The safe apply endpoint automates backup, patch application, testing, service restart, and health verification. It will
automatically roll back to the most recent backup if tests or health checks fail.

## Endpoint

`POST /devops/apply_patch_safe`

### Request body

```json
{
  "patch_id": "123",
  "run_tests": true,
  "test_selector": "apps/api/tests/test_safe_apply.py",
  "restart_services": true
}
```

- `patch_id` accepts:
  - `dev:<id>` for DevPatch entries
  - `patchset:<id>` for PatchSet entries
  - a numeric ID (tries DevPatch first, then PatchSet)
- `run_tests` runs `pytest` (optionally with `test_selector`)
- `restart_services` runs the restart command after a successful apply

### Response

```json
{
  "status": "success",
  "patch_id": "123",
  "backup_id": "backup_20240101T010101Z",
  "rollback": false,
  "test_output": "",
  "steps": [
    {"name": "backup", "status": "success"},
    {"name": "apply", "status": "success"},
    {"name": "tests", "status": "success"},
    {"name": "restart", "status": "success"},
    {"name": "healthcheck", "status": "success"}
  ]
}
```

If a failure occurs, the response includes `status: "failed"`, an `error` message, and a `rollback` flag indicating
whether a restore was attempted.

## Environment variables

- `SAFE_APPLY_REPO_PATH`: repo path used for `git apply` (default: current working directory)
- `SAFE_APPLY_RESTART_COMMAND`: command used for restarting services (default: `docker compose restart`)
- `SAFE_APPLY_HEALTH_URL`: base URL for health checks (default: `http://localhost:8000`)

## Script helper

Run the safe apply pipeline from the CLI:

```bash
export JARVIS_API_URL="http://localhost:8000"
export JARVIS_TOKEN="<owner token>"
scripts/safe_apply.sh 123 apps/api/tests/test_safe_apply.py
```

