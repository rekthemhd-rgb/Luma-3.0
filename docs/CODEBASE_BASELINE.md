# Codebase Baseline (Jarvis)

This document captures the **current** runtime baseline for services, ports, environment variables, and the Android communication contract as implemented in this repo.

**Last verified**: 2026-02-15

## Services + Ports (docker compose)

- `db` (Postgres 15): `5432`
- `redis` (Redis 7): `6379`
- `api` (FastAPI): `8000`
- `worker` (Celery + health app): `9000` (health only)
- `ui` (HTMX UI): `3000`
- `voice` (voice WS + TTS): `7000`
- `vision` (vision API): `8001` (container port 8000)
- `deskcam` (deskcam API): `8002` (container port 8000)

## Service Environment Variables (docker compose)

### api
- `DATABASE_URL=postgresql+psycopg://jarvis:jarvis@db:5432/jarvis`
- `CELERY_BROKER_URL=redis://redis:6379/0`
- `CELERY_RESULT_BACKEND=redis://redis:6379/0`
- `JARVIS_NO_LOGIN=true`
- `JARVIS_KEEP_ALL_TURNS=true`
- `JARVIS_AUTO_RESEARCH=true`
- `JWT_SECRET=dev-secret`
- `DEFAULT_OWNER_EMAIL=owner@example.com`
- `DEFAULT_OWNER_PASSWORD=owner`
- `JARVIS_MASTER_KEY=<env>`
- `VAULT_OBJECT_STORE_PATH=/data/object_store`
- `OLLAMA_URL=<env or http://host.docker.internal:11434>`
- `OLLAMA_MODEL=<env or llama3.1:8b>`

### worker
- `DATABASE_URL=postgresql+psycopg://jarvis:jarvis@db:5432/jarvis`
- `CELERY_BROKER_URL=redis://redis:6379/0`
- `CELERY_RESULT_BACKEND=redis://redis:6379/0`
- `JARVIS_MASTER_KEY=<env>`
- `VAULT_WATCH_PATH=/data/inbox`
- `VAULT_OBJECT_STORE_PATH=/data/object_store`

### ui
- `API_URL=http://api:8000`

### voice
- `API_URL=http://api:8000`
- `VOICE_AUTH_EMAIL=owner@example.com`
- `VOICE_AUTH_PASSWORD=owner`
- `VOICE_TTS_PROVIDER=<env or espeak>`
- `OPENAI_API_KEY=<env>`
- `OPENAI_TTS_MODEL=<env or gpt-4o-mini-tts>`
- `OPENAI_TTS_VOICE=<env or marin>`
- `OPENAI_TTS_SPEED=<env or 1.0>`
- `OPENAI_TTS_INSTRUCTIONS=<env>`
- `PIPER_MODEL_PATH=/models/piper/model.onnx`
- `PIPER_CONFIG_PATH=/models/piper/model.json`
- `PIPER_BINARY=piper`
- `PIPER_SPEAKER=<env>`
- `PIPER_LENGTH_SCALE=<env>`
- `PIPER_NOISE_SCALE=<env>`
- `PIPER_NOISE_W=<env>`
- `VOICE_TEXT_ONLY_FALLBACK=<env or true>`

### vision
- `API_URL=http://api:8000`
- `DEVICE_TOKEN=<env>`

### deskcam
- `API_URL=http://api:8000`
- `VISION_WS_URL=ws://vision:8000/ws/camera`
- `DESKCAM_DEVICE_TOKEN=<env>`
- `DESKCAM_CAMERA_SOURCE=<env or 0>`

## Android ? Server Contract (current)

**Base URL** (HTTP API): user-configured; default for emulator is `http://10.0.2.2:8000`.

**Voice URL** (WebSocket): user-configured; default for emulator is `ws://10.0.2.2:7000/ws/voice`.

### HTTP endpoints used by Android

- `POST /pairing/start`
  - Returns: `{ pairing_code, expires_at }`.

- `POST /devices/register`
  - Body: `{ device_type: "phone", name: "<name>", pairing_code: "<6-digit>" }`
  - Returns: `{ token, scopes, device }`.

- `POST /assistant/command`
  - Header: `X-Device-Token: <device_token>`
  - Body: `{ text, channel: "voice", push_to_talk: true, language, response_language }`
  - Returns: `{ text, language, cards? }`.

- `GET /whoami/device`
  - Header: `X-Device-Token: <device_token>`
  - Returns: `{ device_id, user_id, scopes, device_type?, device_name?, server_version, build_hash }`.

- `POST /location/device/update`
  - Header: `X-Device-Token: <device_token>`
  - Body: `{ lat, lon, accuracy?, source }`

- `GET /approvals/pending`
  - Header: `X-Device-Token: <device_token>` or `Authorization: Bearer <token>`

- `GET /hud/cards?limit=20`
  - Header: `X-Device-Token: <device_token>` or `Authorization: Bearer <token>`

- `GET /connectors`
- `POST /connectors/{provider}/start`

### WebSocket (voice)

- URL: `ws://<host>:7000/ws/voice`
- Client ? Server messages include: `WAKE`, `AUDIO_FRAME`, `CANCEL`, `CLIENT_TTS_START`, `CLIENT_TTS_END`
- Server ? Client messages include: `STATE_UPDATE`, `PARTIAL_TRANSCRIPT`, `FINAL_TRANSCRIPT`, `ASSISTANT_TEXT`, `TTS_AUDIO_FRAME`, `END`

## What ?Communication Works? Means (Happy Path)

A working end-to-end path is defined as:

1. API health endpoints respond: `/health` and `/healthz`.
2. Device onboarding succeeds:
   - Pairing start returns a 6-digit code.
   - Device register with pairing code returns a device token.
3. `/assistant/command` returns a JSON response with `text` and `language` when called with the device token.
4. Voice WS accepts a connection and emits at least `STATE_UPDATE` + `ASSISTANT_TEXT` during a session.

If all four are true, we consider the communication path operational.
