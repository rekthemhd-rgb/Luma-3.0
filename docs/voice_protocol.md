# Voice WebSocket Protocol (v1)

## Overview
The voice service exposes a WebSocket at `/ws/voice` for wakeword, audio streaming,
transcript updates, and TTS streaming. All messages are JSON and include a schema
version field `v` set to `1`.

## Client -> Server
### WAKE
```json
{"v": 1, "type": "WAKE", "text": "Jarvis", "device_token": "device-token", "client_session_id": "uuid"}
```

### AUDIO_FRAME
```json
{
  "v": 1,
  "type": "AUDIO_FRAME",
  "audio_format": "pcm_s16le",
  "sample_rate_hz": 16000,
  "channels": 1,
  "frame_ms": 20,
  "data_base64": "..."
}
```

### COMMAND (fallback text input)
```json
{"v": 1, "type": "COMMAND", "text": "Turn on the desk lamp"}
```

### CANCEL
```json
{"v": 1, "type": "CANCEL"}
```

## Server -> Client
### STATE_UPDATE
```json
{
  "v": 1,
  "type": "STATE_UPDATE",
  "state": "SPEAKING",
  "session_id": 123,
  "language": "de",
  "assistant_text": "Turning on the desk lamp.",
  "ts": "2026-02-11T00:00:00.000000"
}
```

### PARTIAL_TRANSCRIPT / FINAL_TRANSCRIPT
```json
{
  "v": 1,
  "type": "PARTIAL_TRANSCRIPT",
  "text": "turn on the",
  "language": "en",
  "ts": "2026-02-11T00:00:00.000000"
}
```

```json
{
  "v": 1,
  "type": "FINAL_TRANSCRIPT",
  "text": "turn on the desk lamp",
  "language": "en",
  "ts": "2026-02-11T00:00:00.000000"
}
```

### ASSISTANT_TEXT
```json
{
  "v": 1,
  "type": "ASSISTANT_TEXT",
  "text": "Turning on the desk lamp.",
  "language": "en",
  "ts": "2026-02-11T00:00:00.000000"
}
```

### TTS_AUDIO_FRAME
```json
{
  "v": 1,
  "type": "TTS_AUDIO_FRAME",
  "audio_format": "pcm_s16le",
  "sample_rate_hz": 24000,
  "channels": 1,
  "data_base64": "...",
  "is_final": false
}
```
The final frame is marked with `"is_final": true`.

### AUDIO_POLICY
```json
{
  "v": 1,
  "type": "AUDIO_POLICY",
  "policy": "duck",
  "ts": "2026-02-11T00:00:00.000000"
}
```
`policy` can be:
- `duck`: reduce playback and prioritize microphone capture.
- `normal`: resume normal playback behavior.

### END
```json
{"v": 1, "type": "END"}
```

## Configuration
- `VOICE_TTS_PROVIDER` (default: `local`) - local fallback emits deterministic PCM frames.
- `VOICE_TTS_SAMPLE_RATE` (default: `24000`)
- `VOICE_TTS_CHANNELS` (default: `1`)
- `VOICE_TEXT_ONLY_FALLBACK` (default: `false`) - emits one `TTS_AUDIO_FRAME` with `audio_format: "text"`.
- `VOICE_ECHO_GUARD_S` (default: `2.8`) - post-TTS echo-filter window.
- `VOICE_BARGE_IN_MIN_SPEECH_MS` (default: `280`)
- `VOICE_BARGE_IN_ENERGY_THRESHOLD` (default: `260`)
- `VOICE_BARGE_IN_MAX_BUFFER_MS` (default: `6000`)

## Notes
- Errors are returned via `STATE_UPDATE` with an `error` field.
- Clients should ignore unknown fields and event types for forward compatibility.
