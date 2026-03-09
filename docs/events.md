# Events Stream

Jarvis publishes device-facing events through a durable Redis Stream and exposes them over Server-Sent Events (SSE).

## Streaming endpoint

`GET /events` returns a `text/event-stream` response. Clients must include a device token with the `events:read`
scope via `X-Device-Token`.

Each SSE message includes:

- `id`: the Redis Stream entry ID
- `event`: the event type
- `data`: JSON payload with `id`, `type`, `payload`, and `created_at`

## Replay with `Last-Event-ID`

To resume a stream after a disconnect, include the last received event ID:

```
Last-Event-ID: 1708616068503-0
```

The API will replay events newer than that ID and continue streaming new events.

## Retention configuration

Event retention is controlled by Redis Stream trimming:

- `EVENTS_STREAM_KEY` (default: `jarvis:events`)
- `EVENTS_STREAM_MAXLEN` (default: `1000`) — max entries retained
- `EVENTS_STREAM_TRIM_APPROX` (default: `true`) — set to `false` for exact trimming
- `EVENTS_STREAM_BACKEND` (default: `redis`) — set to `memory` for tests

## Publish helper

Server components publish through `event_bus.publish(...)`, which preserves the event ID and timestamp stored in the
stream payload. This enables reliable replay and client-side ordering.

