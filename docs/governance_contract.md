# Governance Contract (Hard Enforcement)

This document defines the **hard governance guarantees** enforced by Jarvis. These rules are enforced in code, not just documented.

## Core Guarantees

1. **Every external action is represented by an `ActionIntent`.**
   - The full action payload is stored encrypted in Vault.
   - Audit logs store only redacted payloads.
2. **`ActionIntent` always triggers an `ApprovalRequest`.**
   - The approval carries only a redacted view of the action payload.
3. **Execution is blocked without approval.**
   - Tool layers must verify the action intent is approved before executing.
   - Approval handlers update the corresponding action intent status.
4. **Kill switch halts autonomous work.**
   - Executor and loop entry points check the kill switch before running.

## ActionIntent Data Model

```
ActionIntent(
  id,
  type,
  payload_hash,
  created_at,
  status
)
```

### Implementation Notes

- **Payload encryption:** full payloads are encrypted and stored with each `ActionIntent`.
- **Redaction:** any audit log entries store redacted payload data.
- **Approval binding:** approval records reference action intents so enforcement is traceable.

## Enforcement Examples

- Attempting to send an email without an approved action intent is rejected.
- Smart-home actions always return a pending approval before execution.
- Trade execution requires an approved action intent tied to its approval request.

