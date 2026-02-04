# Glasses HUD Overlay API

## Overlay card types

Overlay cards are delivered through the HUD card stream and use `card_type`:

- `overlay_label`: `{x,y,w,h,text,priority,ttl_ms,pinned}` — bounding box overlays (0-1 normalized).
- `overlay_hint`: `{text,ttl_ms,pinned}` — short instruction text.
- `overlay_nav`: `{next_turn,eta,arrow,ttl_ms,pinned}` — navigation hints.

## Card delivery

### SSE

`GET /events` (requires device token with `events:read`) returns an event stream.

### WebSocket

`GET /hud/ws?device_token=...` streams HUD cards as JSON arrays. Requires a device token with `hud:read`.

## Pin/unpin

Pinning keeps overlays alive past TTL:

- `POST /hud/pin` `{card_id}`
- `POST /hud/unpin` `{card_id}`

## Vision integration

Vision observations and face tracks generate overlay cards:

- Face tracks → `overlay_label`
- Scene summaries → `overlay_hint`
