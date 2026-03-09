# Developer Mode (Voice Workflow)

Developer Mode lets the owner trigger an automated improvement workflow by voice. When enabled, saying
`"Jarvis, implement: <request>"` will create a ticket, generate a plan and patch set, and request approval before
applying changes.

## Endpoints

- `POST /devmode/enable`
- `POST /devmode/disable`
- `GET /devmode/status`

## Voice commands

- Enable DevMode: `POST /devmode/enable`
- Trigger: `Jarvis, implement: add a new export button to the approvals page`
- Approve: `POST /approvals/{approval_id}/approve`

## Flow

1. Request is captured as an improvement ticket.
2. A plan and patch set are created.
3. A summary (diff/risk/test plan) is returned and approval is required.
4. On approval, `/devops/apply_patch_safe` is invoked to run backup → apply → tests → health checks (with rollback).

