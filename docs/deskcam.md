# Desk Camera Integration

The desk camera service (`apps/deskcam`) streams frames from a fixed USB/IP desk camera into the existing vision pipeline.

## Register a desk camera device token

The desk camera uses a device token with the `vision:write` scope.

1. Authenticate as an owner.
2. Ensure `JARVIS_MASTER_KEY` is set (required for encrypted device tokens).
3. Register the device:

```bash
curl -sS -X POST "http://localhost:8000/devices/register" \
  -H "Authorization: Bearer $OWNER_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"device_type":"pi_cam","name":"Desk Camera"}'
```

Copy the returned `token` into `DESKCAM_DEVICE_TOKEN`.

## Run via Docker Compose

Set environment variables and start the service:

```bash
export DESKCAM_DEVICE_TOKEN="<device token>"
export DESKCAM_CAMERA_SOURCE=0

docker compose up deskcam
```

By default, raw frames are not stored. Only approved snapshots are persisted via the existing approval flow.

## Voice commands

Once the desk camera is streaming observations, these commands use the latest desk observation:

- `Jarvis, was liegt auf dem Tisch?`
- `Jarvis, lies den Text auf dem Blatt.`
- `Jarvis, finde die Schraube.` / `Jarvis, finde das Teil.`

To request a stored snapshot (approval required):

- `Jarvis, speichere einen Schnappschuss.`

