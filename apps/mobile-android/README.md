# Jarvis Remote (Android)

Jarvis Remote is a voice-first Android client for Jarvis with device token pairing, push-to-talk speech input, approvals, and HUD cards.

## Build

```bash
cd apps/mobile-android
./gradlew :app:assembleDebug
```

## Configure

1. Start the Jarvis stack:

```bash
docker compose up -d
```

2. In the app, set **Base URL** to your API host (Android emulator uses `http://10.0.2.2:8000`).
3. Login with the owner email/password (used to fetch approvals/HUD cards).
4. Register the device (owner auth) **or** scan the setup wizard pairing QR (VPN-first if remote). The QR redeems a short-lived pairing code for the device token.

## Minimal E2E

1. Use **Push to Talk** → speak a command (e.g., “Jarvis, schedule a meeting tomorrow”).  
2. Tap **Send** to dispatch the command. The app speaks the response (or “Command sent”).
3. Open **HUD** tab → refresh approvals → approve/reject an action.

## Notes

- Device token is stored in Android Keystore via EncryptedSharedPreferences.
- Approvals can be approved using device token scopes (`approvals:write`) or owner JWT.

