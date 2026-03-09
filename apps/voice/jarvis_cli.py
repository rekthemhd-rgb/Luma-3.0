from __future__ import annotations

import argparse
import asyncio
import json
import os

import websockets


async def listen(uri: str) -> None:
    async with websockets.connect(uri) as websocket:
        print("Jarvis voice CLI ready. Type 'Jarvis, <command>' to start.")

        async def receiver() -> None:
            async for message in websocket:
                payload = json.loads(message)
                event_type = payload.get("type")
                if event_type in {"STATUS", "TTS_AUDIO_FRAME"}:
                    print(f"{event_type}: {payload}")

        receiver_task = asyncio.create_task(receiver())

        try:
            while True:
                line = await asyncio.get_event_loop().run_in_executor(None, input, "> ")
                if not line:
                    continue
                if line.lower().startswith("jarvis"):
                    await websocket.send(json.dumps({"v": 1, "type": "WAKE", "text": "Jarvis"}))
                    command = line.split(",", 1)[1].strip() if "," in line else line[5:].strip()
                    words = command.split()
                    partial = ""
                    for word in words[:-1]:
                        partial = f"{partial} {word}".strip()
                        await websocket.send(
                            json.dumps({"v": 1, "type": "COMMAND", "text": partial, "is_final": False})
                        )
                        await asyncio.sleep(0.05)
                    await websocket.send(
                        json.dumps({"v": 1, "type": "COMMAND", "text": command, "is_final": True})
                    )
                else:
                    print("Say the wakeword: Jarvis, <command>")
        except (KeyboardInterrupt, EOFError):
            receiver_task.cancel()


def main() -> None:
    parser = argparse.ArgumentParser(prog="jarvis")
    subparsers = parser.add_subparsers(dest="command", required=True)
    listen_parser = subparsers.add_parser("listen", help="Start voice CLI")
    listen_parser.add_argument(
        "--url",
        default=os.getenv("JARVIS_VOICE_URL", "ws://localhost:7000/ws/voice"),
        help="Voice websocket URL",
    )
    args = parser.parse_args()
    if args.command == "listen":
        asyncio.run(listen(args.url))


if __name__ == "__main__":
    main()

