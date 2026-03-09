from __future__ import annotations

import argparse
import asyncio
import json
import queue
import threading
from dataclasses import dataclass
from pathlib import Path

import requests
import sounddevice as sd
import soundfile as sf
import speech_recognition as sr
import websockets
from pynput import keyboard
from sseclient import SSEClient
import tkinter as tk


CONFIG_PATH = Path.home() / ".jarvis_desk.json"


@dataclass
class Config:
    api_url: str
    voice_url: str
    device_token: str | None = None
    access_token: str | None = None

    @classmethod
    def load(cls, api_url: str, voice_url: str) -> "Config":
        if CONFIG_PATH.exists():
            data = json.loads(CONFIG_PATH.read_text())
            return cls(
                api_url=data.get("api_url", api_url),
                voice_url=data.get("voice_url", voice_url),
                device_token=data.get("device_token"),
                access_token=data.get("access_token"),
            )
        return cls(api_url=api_url, voice_url=voice_url)

    def save(self) -> None:
        CONFIG_PATH.write_text(
            json.dumps(
                {
                    "api_url": self.api_url,
                    "voice_url": self.voice_url,
                    "device_token": self.device_token,
                    "access_token": self.access_token,
                },
                indent=2,
            )
        )


class JarvisDesk:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.recognizer = sr.Recognizer()
        self.events_queue: queue.Queue[str] = queue.Queue()
        self.events_thread_started = False
        self.root = tk.Tk()
        self.root.title("Jarvis Desk")
        self.root.attributes("-topmost", True)
        self.root.geometry("420x520")

        self.device_var = tk.StringVar(value=config.device_token or "")
        self.access_var = tk.StringVar(value=config.access_token or "")
        self.command_var = tk.StringVar()
        self.response_var = tk.StringVar()

        self._build_ui()
        self._start_hotkey()
        self._start_events_stream()

    def _build_ui(self) -> None:
        tk.Label(self.root, text="Device Token").pack()
        tk.Entry(self.root, textvariable=self.device_var, width=60).pack()
        tk.Label(self.root, text="Owner JWT (optional)").pack()
        tk.Entry(self.root, textvariable=self.access_var, width=60).pack()
        tk.Button(self.root, text="Save Tokens", command=self.save_tokens).pack(pady=4)
        tk.Button(self.root, text="Redeem Pairing Code", command=self.redeem_pairing_code).pack(pady=2)

        tk.Label(self.root, text="Command").pack()
        tk.Entry(self.root, textvariable=self.command_var, width=60).pack()
        tk.Button(self.root, text="Send Text Command", command=self.send_text_command).pack(pady=4)
        tk.Button(self.root, text="Refresh Approvals", command=self.refresh_approvals).pack(pady=2)

        tk.Label(self.root, text="Approvals").pack()
        self.approvals_list = tk.Listbox(self.root, width=60, height=6)
        self.approvals_list.pack()
        tk.Button(self.root, text="Approve Selected", command=self.approve_selected).pack(pady=2)
        tk.Button(self.root, text="Reject Selected", command=self.reject_selected).pack(pady=2)

        tk.Label(self.root, text="Events").pack()
        self.events_box = tk.Text(self.root, width=60, height=10)
        self.events_box.pack()

        tk.Label(self.root, textvariable=self.response_var, wraplength=380).pack(pady=8)

        self.root.after(500, self._drain_events)

    def save_tokens(self) -> None:
        self.config.device_token = self.device_var.get().strip() or None
        self.config.access_token = self.access_var.get().strip() or None
        self.config.save()
        self._start_events_stream()

    def redeem_pairing_code(self) -> None:
        raw_value = self.device_var.get().strip()
        if not raw_value:
            self.response_var.set("Missing pairing code.")
            return
        pairing_token = raw_value
        if raw_value.startswith("jarvis-pair:"):
            pairing_token = raw_value.removeprefix("jarvis-pair:").strip()
        res = requests.post(
            f"{self.config.api_url}/devices/pair/complete",
            json={"pairing_token": pairing_token},
            timeout=10,
        )
        if res.status_code != 200:
            self.response_var.set("Pairing failed. Check the code and try again.")
            return
        device_token = res.json().get("device_token")
        if device_token:
            self.device_var.set(device_token)
            self.config.device_token = device_token
            self.config.save()
            self.response_var.set("Pairing complete. Device token saved.")
            self._start_events_stream()

    def send_text_command(self) -> None:
        text = self.command_var.get().strip()
        if not text:
            return
        response = self._send_transcript(text)
        if response:
            self.response_var.set(response)

    def refresh_approvals(self) -> None:
        token = self.access_var.get().strip()
        if not token:
            return
        res = requests.get(
            f"{self.config.api_url}/approvals/pending",
            headers={"Authorization": f"Bearer {token}"},
            timeout=10,
        )
        approvals = res.json() if res.status_code == 200 else []
        self.approvals_list.delete(0, tk.END)
        for approval in approvals:
            display = f"{approval['id']} | {approval['action_type']} | {approval['summary_md'][:80]}"
            self.approvals_list.insert(tk.END, display)

    def approve_selected(self) -> None:
        selection = self.approvals_list.curselection()
        if not selection:
            return
        approval_id = self.approvals_list.get(selection[0]).split("|")[0].strip()
        self._send_approval(approval_id, "approve")

    def reject_selected(self) -> None:
        selection = self.approvals_list.curselection()
        if not selection:
            return
        approval_id = self.approvals_list.get(selection[0]).split("|")[0].strip()
        self._send_approval(approval_id, "reject")

    def _send_approval(self, approval_id: str, action: str) -> None:
        headers = {}
        token = self.access_var.get().strip()
        device = self.device_var.get().strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        elif device:
            headers["X-Device-Token"] = device
        requests.post(
            f"{self.config.api_url}/approvals/{approval_id}/{action}",
            headers=headers,
            json={},
            timeout=10,
        )
        self.refresh_approvals()

    def _start_hotkey(self) -> None:
        def on_activate():
            threading.Thread(target=self._record_and_send, daemon=True).start()

        self.listener = keyboard.GlobalHotKeys({"<ctrl>+<space>": on_activate})
        self.listener.start()

    def _record_and_send(self) -> None:
        duration = 5
        fs = 16000
        recording = sd.rec(int(duration * fs), samplerate=fs, channels=1)
        sd.wait()
        file_path = Path("jarvis_recording.wav")
        sf.write(file_path, recording, fs)
        with sr.AudioFile(str(file_path)) as source:
            audio_data = self.recognizer.record(source)
        try:
            text = self.recognizer.recognize_google(audio_data)
        except sr.UnknownValueError:
            self.response_var.set("Could not understand audio.")
            return
        except sr.RequestError as exc:
            self.response_var.set(f"Speech recognition error: {exc}")
            return
        response = self._send_transcript(text)
        if response:
            self.response_var.set(response)

    def _send_transcript(self, text: str) -> str | None:
        if not self.device_var.get().strip():
            self.response_var.set("Missing device token.")
            return None
        payloads = [
            {"type": "WAKE", "text": "Jarvis"},
            {"type": "COMMAND", "text": text, "is_final": True},
        ]

        async def _send():
            async with websockets.connect(self.config.voice_url) as ws:
                for payload in payloads:
                    await ws.send(json.dumps(payload))
                response_text = None
                async for msg in ws:
                    data = json.loads(msg)
                    if data.get("type") == "assistant_response":
                        response_text = data.get("text")
                        break
                return response_text

        return asyncio.run(_send())

    def _start_events_stream(self) -> None:
        if self.events_thread_started:
            return
        def stream():
            token = self.device_var.get().strip()
            if not token:
                return
            headers = {"X-Device-Token": token}
            url = f"{self.config.api_url}/events"
            for event in SSEClient(url, headers=headers):
                if event.data:
                    self.events_queue.put(event.data)

        threading.Thread(target=stream, daemon=True).start()
        self.events_thread_started = True

    def _drain_events(self) -> None:
        while not self.events_queue.empty():
            payload = self.events_queue.get()
            self.events_box.insert(tk.END, payload + "\n")
            self.events_box.see(tk.END)
        self.root.after(500, self._drain_events)

    def run(self) -> None:
        self.root.mainloop()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api-url", default="http://localhost:8000")
    parser.add_argument("--voice-url", default="ws://localhost:7000/ws/voice")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    config = Config.load(args.api_url, args.voice_url)
    app = JarvisDesk(config)
    app.run()


if __name__ == "__main__":
    main()

