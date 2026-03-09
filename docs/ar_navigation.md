# AR Client Navigation Cards

Jarvis exposes navigation state via HUD cards and dedicated navigation endpoints. AR clients can poll
the navigation endpoints and subscribe to the server-sent event stream to render real-time updates.

## Endpoints

### Start navigation
`POST /nav/start`

Request body:
```json
{
  "destination": "1 Market St, SF"
}
```

Response fields:
- `destination`, `origin`, `mode`
- `eta_minutes`, `next_step`
- `status` ("active")

### Current navigation
`GET /nav/current`

Returns the active navigation session, or `null` if none.

### Stop navigation
`POST /nav/stop`

Stops the active navigation session and returns the stopped session (or `null` if none).

## Event stream

Listen for the `nav_update` event on the SSE stream (`/events`) to refresh UI/AR overlays:

```json
{
  "type": "nav_update",
  "payload": {
    "status": "active",
    "destination": "1 Market St, SF"
  }
}
```

## HUD card payload

Navigation HUD cards use `card_type = "navigation"` with payload:

```json
{
  "destination": "1 Market St, SF",
  "eta_minutes": 18,
  "next_step": "Head north on 1st St",
  "status": "active"
}
```

Suggested rendering:
- Header: "Navigation"
- Primary line: destination
- Secondary line: ETA minutes
- Tertiary line: next step

