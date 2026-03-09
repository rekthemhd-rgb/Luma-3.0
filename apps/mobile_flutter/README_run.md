# Jarvis Mobile Client

This Flutter app connects to the Jarvis backend.
It sends text commands to `/assistant/command`.

## Run

1. Install Flutter.
2. In `lib/api.dart`, set `serverBaseUrl` to the server IP.
3. Install dependencies:
   ```bash
   flutter pub get
   ```
4. Start the app:
   ```bash
   flutter run
   ```

Notes:
- The wakeword is "Hey Jarvis".
- Commands are transcribed on-device and sent as text.
