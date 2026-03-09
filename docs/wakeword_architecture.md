# Wakeword Architecture

## Overview
Jarvis wakeword detection runs on client devices (mobile, desktop, glasses). The server does **not** perform wakeword detection during onboarding. Clients open a short-lived wake session window when they detect the wakeword, and the server accepts voice commands during that window without requiring repeated wakeword phrases.

## Wake Session Window
- A client sends a `WAKE` event when the wakeword is detected.
- The server opens a 15-second wake session window for that device/session.
- Commands sent during the window are accepted without additional wakeword prompts.
- Outside the window, clients must set `push_to_talk: true` or send another `WAKE` event.

## Voice Gateway Contract
Clients (or the voice gateway) send these message types:

| Type | Purpose | Required Fields |
| --- | --- | --- |
| `WAKE` | Start a wake session window. | `session_id` (or device token header) |
| `COMMAND` | Send a voice command. | `text`, `session_id`, optional `push_to_talk` |
| `CANCEL` | Cancel a wake session (false positive). | `session_id` |

## Diagnostics
Wakeword diagnostics are tracked per device:
- Wake events
- Misses (no command within the wake window)
- False positives (wake followed by cancel)
- Average latency (wake → command)

The `/diagnostics` endpoint and UI surface these metrics under the Wakeword section.

## Client Guidance
- Prefer `WAKE` events from local wakeword detection.
- Use `push_to_talk` when wakeword reliability is low or for explicit intent.
- Ensure the client is paired (device token) to associate wake metrics with a device.

