# Voice WebSocket Protocol (v1)

## Overview
The voice service exposes a WebSocket at `/ws/voice` for wakeword, command, and TTS streaming. All messages are JSON and include a schema version field `v` set to `1`.

## Client → Server
### WAKE
```json
{"v": 1, "type": "WAKE", "text": "Atlas"}
```

### COMMAND
```json
{"v": 1, "type": "COMMAND", "text": "Turn on the desk lamp", "is_final": true, "push_to_talk": false}
```

### CANCEL
```json
{"v": 1, "type": "CANCEL"}
```

## Server → Client
### STATUS
Status updates for state changes and assistant metadata.
```json
{
  "v": 1,
  "type": "STATUS",
  "state": "SPEAKING",
  "session_id": 123,
  "assistant_text": "Turning on the desk lamp.",
  "ts": "2025-03-05T00:00:00.000000"
}
```

### TTS_AUDIO_FRAME
Streaming audio frames (PCM 16-bit by default) with base64 payloads.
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

## Configuration
- `VOICE_TTS_PROVIDER` (default: `local`) — currently supports a local single-user provider that emits PCM silence frames for deterministic streaming.
- `VOICE_TTS_SAMPLE_RATE` (default: `24000`)
- `VOICE_TTS_CHANNELS` (default: `1`)
- `VOICE_TEXT_ONLY_FALLBACK` (default: `false`) — when enabled, the service emits STATUS payloads with `tts_text_chunk` and `tts_done` instead of audio frames.

## Notes
- All error conditions are reported via `STATUS` payloads with an `error` field.
- Clients should ignore unknown fields for forward compatibility.
