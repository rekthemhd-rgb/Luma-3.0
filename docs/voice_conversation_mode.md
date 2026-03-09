# Voice Conversation Mode

## Overview
This mode delivers a "Jarvis" voice experience using push-to-talk (PTT). The user taps "Talk", speaks naturally, Jarvis responds, and the conversation continues hands-free until the user ends it or times out.

## Protocol
Android uses **local STT** (Vosk) and sends **text only** to `POST /assistant/command`.
No audio is streamed to the server in this mode.

## State Machine (Android Client Authority)
Text diagram:

```
IDLE
  └─(START)→ LISTENING_USER
LISTENING_USER
  ├─(SPEECH_START)→ SENDING_AUDIO
  ├─(SPEECH_END)→ THINKING
  └─(TIMEOUT/STOP)→ ENDING
SENDING_AUDIO
  ├─(SPEECH_END)→ THINKING
  └─(STOP)→ ENDING
THINKING
  ├─(RESPONSE_READY)→ SPEAKING
  └─(STOP)→ ENDING
SPEAKING
  ├─(TTS_DONE)→ WAITING_USER
  └─(STOP)→ ENDING
WAITING_USER
  ├─(SPEECH_START)→ SENDING_AUDIO
  ├─(TIMEOUT)→ ENDING
  └─(STOP)→ ENDING
ENDING
  └─(END)→ IDLE
```

## Tuning Parameters
Defined in Android `ConversationConfig`:
- `base_silence_ms = 650`
- `min_silence_ms = 450` (fast speech)
- `max_silence_ms = 1100` (slow speech)
- `max_listen_ms = 18000`
- `wait_min_ms = 6000`
- `wait_max_ms = 10000`
- `prompt_wait_ms = 6000`

Adaptive silence uses a short speech-activity window (2s) to scale the silence threshold between 450–1100ms.

## Turn-Taking Behavior
- Barge-in is off by default.
- If the user speaks while Jarvis is speaking, the current sentence finishes, then the system yields to the user.
- After TTS completes, the mic remains armed for 6–10 seconds (adaptive). If silence continues, Jarvis prompts once ("Mh?" / "Yeah?"), then ends after another timeout.

## Stop Phrases
German:
- `stop`
- `stopp`
- `danke`
- `das war's`
- `passt`
- `genug`

English:
- `stop`
- `thanks`
- `that's all`
- `cancel`
- `goodbye`

When detected, Jarvis replies with a short acknowledgement and ends the session.

## Privacy Defaults
- Raw audio is not stored by default.
- Persisted: final transcript, assistant response, session metadata.
- Audio retention can be enabled explicitly via the privacy policy (web UI).

## How To Run Locally
1. Start services with Docker:
   - `docker compose up -d --build`
2. Ensure `VOICE_TTS_PROVIDER` is set (default `local`).
3. Open the Android app, set:
   - Base URL: `http://10.0.2.2:8000`
4. Tap "Talk" and speak your request.

## Smoke Script
Use the Android app (local STT) or send a text command:
```bash
curl -X POST http://localhost:8000/assistant/command \
  -H "X-Device-Token: <TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"text":"Hallo Jarvis","channel":"voice","push_to_talk":true,"language":"de"}'
```

## Troubleshooting
- **No response / Missing device token**: confirm the phone is paired and the device token is set.
- **No audio capture**: confirm `RECORD_AUDIO` permission.
- **TTS silence**: ensure the Android device TTS is enabled.
- **Session stops when backgrounded**: this mode requires the app in foreground.
