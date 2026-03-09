# Jarvis Monorepo

Jarvis is a minimal control plane monorepo with FastAPI, Celery, PostgreSQL, Redis, and a lightweight HTMX UI.
Docker images pin Python 3.11 for consistency across services.

## Quickstart (one command)

For a simple, user-friendly setup, run:

```bash
./scripts/setup.sh
```

This will create a local `.env` with default credentials (if missing) and start all services with Docker Compose.

## Quickstart (manual)

```bash
docker compose up --build
```

API will be available at `http://localhost:8000` and the UI at `http://localhost:3000`.

Single-owner mode (no login):
- No UI/API login required.
- Device tokens are still required for device actions.

## Setup Wizard

Open `http://localhost:3000/setup` to complete first-run configuration: create the owner, pair a device token via QR (VPN-first for remote devices), set language/wakeword, configure privacy defaults, and run diagnostics. If you plan to save Home Assistant tokens or use device pairing, set `JARVIS_MASTER_KEY` first.

## Mobile app (Jarvis Remote)

Android client lives in `apps/mobile-android`. Build with `./gradlew :app:assembleDebug` and follow the pairing steps in `apps/mobile-android/README.md`.

## Desktop client (Jarvis Desk)

Desktop client lives in `apps/desktop`. Run `python main.py --api-url http://localhost:8000 --voice-url ws://localhost:7000/ws/voice` to pair a device token and use push-to-talk.

PC control (approved local actions) can be enabled via `apps/desktop/pc_agent.py` and API env:
- `PC_CONTROL_AGENT_URL`
- `PC_CONTROL_AGENT_TOKEN`
Use the UI page `http://localhost:3000/pc-control` to submit desktop actions for approval.

## Fixed desk camera (Jarvis DeskCam)

Desk camera integration lives in `apps/deskcam`. Follow `docs/deskcam.md` to register a `desk_camera` device token, stream desk frames into the vision pipeline, and request approved snapshots via voice.

## Update / future changes

To pull and rebuild the latest services in a friendly way:

```bash
./scripts/update.sh
```

If you customize `.env`, the update script will keep it intact.

## Security baseline

- JWT auth enforced on `/tasks` (OWNER/OPERATOR roles).
- Rate limits (per minute):
  - `/assistant/command`: 30 requests per device token.
  - `/events`: 120 requests per device token.
  - `/auth/login`, `/auth/register`: 10 requests per client IP.
- Rate limit violations return HTTP 429 with `Retry-After`.
- CORS origins configured via `CORS_ALLOW_ORIGINS`; wildcard disabled in production (`JARVIS_ENV=production`).

## Autonomy framework (L0–L3)

Jarvis enforces a deterministic autonomy policy with audit + undo for low-risk actions.

**Levels**
- `L0` Observe: no execution.
- `L1` Prepare: drafts/plans only.
- `L2` Act Low Risk: reversible, local-only actions may execute without approval.
- `L3` Commit: explicit approval required for anything with external/money/security impact.

**Risk policy**
- `HIGH` if external/money/security side effects, non-reversible, or uncertain.
- `MEDIUM` for local but potentially disruptive actions.
- `LOW` for reversible, local-only actions.

**Settings**
- `autonomy_level`: default `L1`.

**Adaptive Implicit Policy (Auto -> Ask)**
- Purpose: reduce wrong autonomous execution when repeated clarification signals indicate ambiguity.
- Scope: currently applied to implicit patterns (for example implicit follow-up actions).
- Runtime behavior:
  - `auto` policy can be elevated to `adaptive_ask` when clarification bias is high.
  - the same pattern can relax back to auto when stable success history is strong (hysteresis).

Environment controls:
- `JARVIS_ADAPTIVE_POLICY_ENABLED` (default: `true`)
- `JARVIS_ADAPTIVE_POLICY_DELTA_THRESHOLD` (default: `-0.1`)
- `JARVIS_ADAPTIVE_POLICY_RELAX_MIN_TOTAL` (default: `6`)
- `JARVIS_ADAPTIVE_POLICY_RELAX_MIN_SUCCESS` (default: `6`)
- `JARVIS_ADAPTIVE_POLICY_RELAX_MAX_FAILURE` (default: `1`)
- `JARVIS_ADAPTIVE_POLICY_RELAX_MIN_SCORE` (default: `5`)
- Diagnostics UI supports `Apply Recommendation` and `Reset Override`; overrides are stored in `runtime_env:JARVIS_ADAPTIVE_POLICY_*` settings keys (takes precedence over process env). It also shows last auto-review status.
- Diagnostics UI also supports `Run Auto-Review Now` (queues `worker.adaptive_policy_auto_review` when Celery is enabled).

Automatic daily review (worker):
- `ADAPTIVE_POLICY_AUTO_REVIEW_INTERVAL` (default: `86400`)
- `ADAPTIVE_POLICY_AUTO_APPLY_ENABLED` (default: `false`)
- `ADAPTIVE_POLICY_AUTO_APPLY_MIN_CONFIDENCE` (default: `0.75`)
- `ADAPTIVE_POLICY_AUTO_APPLY_ALLOWED_PROFILES` (default: `strict_safety,balanced`)

Recommended profiles:
- `dev`:
  - `JARVIS_ADAPTIVE_POLICY_ENABLED=true`
  - `JARVIS_ADAPTIVE_POLICY_DELTA_THRESHOLD=-0.2`
  - keeps adaptive forcing conservative while iterating.
- `prod`:
  - `JARVIS_ADAPTIVE_POLICY_ENABLED=true`
  - `JARVIS_ADAPTIVE_POLICY_DELTA_THRESHOLD=-0.1`
  - defaults for balanced safety/autonomy.
- `strict-safety`:
  - `JARVIS_ADAPTIVE_POLICY_ENABLED=true`
  - `JARVIS_ADAPTIVE_POLICY_DELTA_THRESHOLD=-0.05`
  - stronger ask-first tendency.

## Testing

Run tests inside the API container:

```bash
docker compose build api
docker compose up -d
docker compose exec -T api pytest -q
```

Notes:
- `apps/api/tests` is mounted into the API container at `/app/apps/api/tests`.
- `pytest` is installed in the API image via `apps/api/requirements-test.txt`.

Release gate block (used for autonomy/governance readiness):

```bash
docker compose exec -T api pytest \
  apps/api/tests/test_diagnostics.py \
  apps/api/tests/test_guardrails.py \
  apps/api/tests/test_e2e_goldens.py \
  apps/api/tests/test_approvals.py \
  apps/api/tests/test_attention_api.py \
  apps/api/tests/test_proactive_attention_engine.py \
  apps/api/tests/test_autonomy_settings.py \
  -q
```

Adaptive policy review (real signal calibration):

```bash
python scripts/review_adaptive_policy.py
```

Optional:
- `python scripts/review_adaptive_policy.py --json`
- `API_BASE_URL=http://localhost:8000 ADAPTIVE_REVIEW_EMAIL=owner@example.com ADAPTIVE_REVIEW_PASSWORD=owner python scripts/review_adaptive_policy.py`

## Proactive Attention E2E Smoke

Deterministic end-to-end verification script:

```bash
python scripts/verify_attention_e2e.py
```

What it does:
- runs `alembic upgrade head`
- seeds a world snapshot with a calendar event in 30 minutes
- triggers `worker.attention_proactive_tick` once
- verifies `/attention/queue` contains a calendar signal
- verifies `/attention/policy` exposes default fields

## Retrieval Resolver E2E Smoke

Deterministic resolver verification script:

```bash
python scripts/verify_retrieval_e2e.py
```

What it does:
- runs `alembic upgrade head`
- seeds two similar files for one user/device
- queries `/world/resolve_query` and expects disambiguation options
- sends `/world/resolve_feedback` with chosen option
- re-queries and verifies the chosen entity ranks first
- `allowed_low_risk_actions`: allowlist of action types permitted in `L2`.
- `quiet_hours`: `{ "enabled": bool, "start_hour": int, "end_hour": int }` (reduces proactive interrupts).

**Endpoints**
- `GET /autonomy/settings` → current autonomy settings.
- `PATCH /autonomy/settings` → update settings.
- `POST /autonomy/undo` → undo the last low-risk action.

## Mini-PC install (systemd + backups)

1. **Clone + configure**

```bash
sudo mkdir -p /opt/jarvis
sudo chown "$USER":"$USER" /opt/jarvis
git clone <your-repo-url> /opt/jarvis
cd /opt/jarvis
cp .env.example .env
```

2. **Enable systemd services**

```bash
sudo cp infra/systemd/jarvis.service /etc/systemd/system/jarvis.service
sudo cp infra/systemd/jarvis-update.service /etc/systemd/system/jarvis-update.service
sudo systemctl daemon-reload
sudo systemctl enable --now jarvis.service
```

3. **Nightly backups (14 days rotation)**

```bash
sudo mkdir -p /backups
sudo cp infra/scripts/backup.sh /usr/local/bin/jarvis-backup
sudo chmod +x /usr/local/bin/jarvis-backup
echo "0 2 * * * root BACKUP_DIR=/backups DATABASE_URL=postgresql+psycopg://jarvis:jarvis@localhost:5432/jarvis /usr/local/bin/jarvis-backup" | sudo tee /etc/cron.d/jarvis-backup
```

4. **Restore**

```bash
sudo cp infra/scripts/restore.sh /usr/local/bin/jarvis-restore
sudo chmod +x /usr/local/bin/jarvis-restore
DATABASE_URL=postgresql+psycopg://jarvis:jarvis@localhost:5432/jarvis jarvis-restore /backups/jarvis_<timestamp>.sql.gz
```

> **Note:** `jarvis.service` assumes the repo is in `/opt/jarvis`. Adjust `WorkingDirectory` in the unit file if you deploy elsewhere.

## Voice CLI (optional)

Start a local voice client after the stack is running:

```bash
./jarvis listen
```

## Database migrations

The API auto-creates tables on startup for local development. To run Alembic explicitly:

```bash
docker compose exec api alembic upgrade head
```

## Example API calls

```bash
# Create a goal-driven task
curl -X POST http://localhost:8000/goals \
  -H "Authorization: Bearer <TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"goal_type":"daily_briefing","payload":{"focus":"operations"}}'

# Login to get JWT
curl -X POST http://localhost:8000/auth/login \
  -d "username=owner@example.com" \
  -d "password=owner"

# Create a task
curl -X POST http://localhost:8000/tasks \
  -H "Authorization: Bearer <TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"name":"Demo Task","description":"Sample run"}'

# Run a task
curl -X POST http://localhost:8000/tasks/1/run \
  -H "Authorization: Bearer <TOKEN>"

# Cancel a task
curl -X POST http://localhost:8000/tasks/1/cancel \
  -H "Authorization: Bearer <TOKEN>"

# Store memory
curl -X POST http://localhost:8000/memory \
  -H "Authorization: Bearer <TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"type":"semantic","content":"Wi-Fi runbook updated","tags":["ops"]}'

# Search memory
curl -X GET "http://localhost:8000/memory/search?q=runbook"

# Toggle kill switch
curl -X PUT http://localhost:8000/settings/1 \
  -H "Authorization: Bearer <TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"key":"kill_switch","value":"true"}'
```

## OAuth (dev) setup

Set a master key (32-byte base64) for encrypting tokens and configure OAuth client IDs.

```bash
export JARVIS_MASTER_KEY=$(python - <<'PY'
import base64
print(base64.b64encode(b"0123456789abcdef0123456789abcdef").decode())
PY
)
export GOOGLE_CLIENT_ID="your-google-client-id"
export GOOGLE_REDIRECT_URI="http://localhost:8000/connectors/google/callback"
```

Start the connector flow:

```bash
curl -X POST http://localhost:8000/connectors/google/start \
  -H "Authorization: Bearer <TOKEN>"
```

Email APIs (requires Google connector):

```bash
curl -X GET "http://localhost:8000/email/search?q=from:me" \
  -H "Authorization: Bearer <TOKEN>"

curl -X POST http://localhost:8000/email/drafts \
  -H "Authorization: Bearer <TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"to":["user@example.com"],"subject":"Hello","body":"Draft body"}'
```

Calendar APIs (requires Google connector):

```bash
curl -X GET "http://localhost:8000/calendar/events?from=2026-01-01T00:00:00Z&to=2026-01-08T00:00:00Z" \
  -H "Authorization: Bearer <TOKEN>"

curl -X GET "http://localhost:8000/calendar/free?duration=30&from=2026-01-01T09:00:00Z&to=2026-01-01T17:00:00Z" \
  -H "Authorization: Bearer <TOKEN>"

curl -X POST http://localhost:8000/calendar/events \
  -H "Authorization: Bearer <TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"title":"Sync","start":"2026-01-01T10:00:00Z","end":"2026-01-01T10:30:00Z","location":"Room","attendees":["a@example.com"]}'
```

Research APIs:

```bash
curl -X POST http://localhost:8000/research \
  -H "Authorization: Bearer <TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"query":"jarvis control plane"}'
```

## Trading decision support (no autonomous trading)

Jarvis can collect market intel, apply strategy rules, and propose trades, but it will **never execute trades without explicit approval**. Paper trading is enabled by default until a human turns it off.

Key endpoints:
- `GET /trading/market-intel?query=...` for market research summaries.
- `POST /trading/proposals` to create trade proposals with thesis, entry/exit, sizing, and risk limits.
- `POST /trading/proposals/{id}/request-approval` to create an approval before execution.
- `POST /approvals/{approval_id}/approve` to execute the trade through the broker tool.

Risk controls are enforced server-side: max position size, max daily loss, max trades per day, and optional instrument whitelist. Update them via:

```bash
curl -X PATCH http://localhost:8000/trading/config \
  -H "Authorization: Bearer <TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"max_position_size": 1000, "max_daily_loss": 500, "max_trades_per_day": 5, "paper_trading_enabled": true}'
```

## HUD cards & AR client integration

Jarvis emits structured HUD cards and event streams for future AR glasses clients.

**HUD API**
- `GET /hud/state` -> counts of active cards and pending approvals.
- `GET /hud/cards?limit=20` -> list of active cards (card_type, payload, priority).
- `POST /hud/ack` with `{ "card_id": <id> }` -> acknowledge a card.

**Event stream**
- `GET /events` (Server-Sent Events) emits:
  - `new_task`
  - `task_update`
  - `new_approval`
  - `incoming_email_triage`
  - `voice_session_state`

**AR client flow (example)**
1. Connect to `/events` and listen for new events.
2. Fetch latest cards from `/hud/cards`.
3. Render cards in priority order; acknowledge via `/hud/ack`.

## Repo layout

```
/README.md
/docker-compose.yml
/apps/api
/apps/worker
/apps/ui
/libs/core
/infra
```

## Tests

```bash
docker compose exec api pytest
```

If running locally without Docker, install `apps/api/requirements.txt` plus `apps/api/requirements-test.txt`.

Optional dependencies:
- `openai-whisper` is available in `apps/api/requirements-optional.txt` and `apps/worker/requirements-optional.txt` for
  deployments that need local transcription (it pulls in heavier ML dependencies).

