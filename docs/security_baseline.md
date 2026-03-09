# Security Baseline (Single-User Local Deployment)

This document describes the current security posture for a **single-user local** Jarvis deployment as implemented in this repo.

## Scope
- Local docker-compose deployment (API, worker, UI, voice, vision, deskcam).
- Primary user is the OWNER account (default in `docker-compose.yml`).

## Authentication & Authorization
- **JWT auth** is required for protected user endpoints via `Authorization: Bearer <token>`.【F:apps/api/app/deps.py†L16-L54】
- **Device token auth** is required for device-scoped endpoints via `X-Device-Token`. Tokens are hashed and tracked with scopes.【F:apps/api/app/deps.py†L57-L92】【F:libs/core/models.py†L98-L112】
- **Device admin endpoints** are restricted to OWNER/OPERATOR roles (list/get/state).【F:apps/api/app/routers/devices.py†L44-L59】【F:apps/api/app/routers/devices.py†L96-L119】【F:apps/api/app/routers/devices.py†L196-L203】
- **Kill switch** is OWNER-only and enforced on sensitive actions via `enforce_kill_switch`.【F:apps/api/app/routers/safety.py†L20-L37】【F:apps/api/app/deps.py†L112-L116】

## Rate Limiting (Fail-Closed for Critical Routes)
- Rate limiting applies to `/auth/login`, `/auth/register`, `/assistant/command`, `/events`, `/admin/sql`, and `/data/*`.【F:apps/api/app/rate_limit.py†L85-L124】
- **Critical routes** (`/auth/login`, `/auth/register`, `/assistant/command`) fail closed when Redis is unavailable and return `503` with `error_code=rate_limiter_unavailable`.【F:apps/api/app/rate_limit.py†L129-L156】

## Vision Websocket Access Control
- `/ws/camera` requires a **device token** query param and validates it against the API’s vision device session endpoint (`vision:write` scope). Unauthorized connections are rejected.【F:apps/vision/app/main.py†L40-L76】

## Transport & CORS
- CORS origins are configured by `CORS_ALLOW_ORIGINS`; wildcard is disallowed in production (`JARVIS_ENV=production`).【F:apps/api/app/main.py†L83-L95】

## Operational Defaults (Local)
- Default owner credentials come from env (`DEFAULT_OWNER_EMAIL`, `DEFAULT_OWNER_PASSWORD`) in compose for local use only.【F:docker-compose.yml†L39-L42】
- Health endpoints exist on API, voice, vision, worker for local checks (`/healthz`, `/readyz`).【F:apps/api/app/main.py†L156-L170】【F:apps/voice/app/main.py†L19-L26】【F:apps/vision/app/main.py†L19-L26】【F:apps/worker/health_app.py†L8-L17】

## Recommended Local Practices
1. Set `JARVIS_MASTER_KEY` before generating device tokens or pairing secrets.
2. Rotate device tokens after pairing a device.
3. Keep the compose stack bound to localhost (do not expose to the public internet).
4. Use a strong, non-default OWNER password for any persistent environment.

