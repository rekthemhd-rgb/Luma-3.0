# Jarvis Desk (Desktop)

Jarvis Desk is a lightweight desktop companion for Jarvis with push-to-talk, device token pairing, and a small always-on-top panel for approvals and HUD events.

## Features

- Hotkey push-to-talk: **CTRL+SPACE**
- Optional wakeword fallback: sends "Jarvis" wakeword before transcripts
- Streams text transcripts to the Voice Gateway (`/ws/voice`)
- Displays latest HUD/event cards from `/events`
- Approvals view (owner JWT optional)
- Device token stored locally in a config file

## Setup

```bash
cd apps/desktop
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Run

```bash
python main.py --api-url http://localhost:8000 --voice-url ws://localhost:7000/ws/voice
```

### Pairing

1. Paste the device token or pairing code from the Setup Wizard into the UI and click **Redeem Pairing Code** (VPN-first if remote).
2. (Optional) Paste an owner JWT to view approvals and HUD cards.

## Minimal E2E

1. Press **CTRL+SPACE** to record (5s window) and send a command.
2. The desktop panel displays the assistant response text.
3. Refresh approvals and click approve/reject on an item.

## Notes

- The voice gateway expects transcript events; the desktop client performs local speech-to-text using the system microphone.
- For mini-PC setups on the same LAN, set `--api-url` and `--voice-url` to the mini-PC host to act as a remote microphone node.
- If local speech recognition fails, you can enter text directly and press **Send**.

## Local PC Control Agent (v1)

This agent lets Jarvis execute approved local desktop actions (`move`, `click`, `type`, `hotkey`, `open_url`, `wait`, `launch_app`, `terminate_process`) on your PC.

Run:

```bash
set PC_AGENT_TOKEN=change-me-now
python pc_agent.py --host 127.0.0.1 --port 8765
```

Optional env:
- `PC_AGENT_ALLOWED_ACTIONS` (default: `move,click,type,hotkey,open_url,wait,launch_app,terminate_process`)
- `PC_AGENT_HOST` (default: `127.0.0.1`)
- `PC_AGENT_PORT` (default: `8765`)

Agent endpoints:
- `POST /execute` with `X-Agent-Token`
- `GET /state` with `X-Agent-Token` (pointer/screen/foreground window + foreground process feedback)

API side must be configured with:
- `PC_CONTROL_AGENT_URL` (example: `http://host.docker.internal:8765`)
- `PC_CONTROL_AGENT_TOKEN` (must match `PC_AGENT_TOKEN`)

