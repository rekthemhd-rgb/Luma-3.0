"""Jarvis Desktop Client using PySide6.

This application provides a simple desktop interface to the Jarvis backend.
It features a dark themed layout with a sidebar, conversation view and a
dashboard. Audio interaction is transcribed locally and sent to the
`/assistant/command` endpoint as text.

Features
--------
* Always-on mode with wake word "Hey Jarvis".
* Conversation mode that records speech, transcribes locally, queries the
  backend and displays the response. After each reply the client listens again
  until 7 seconds of silence are detected.
* Microphone is not accessed while Jarvis is speaking.
"""

from __future__ import annotations

import os
import sys
import time
import uuid
from typing import Optional

import httpx
import numpy as np
import sounddevice as sd
from faster_whisper import WhisperModel
from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


BG_COLOR = "#030712"
ELEMENT_COLOR = "#111827"
ACCENT_COLOR = "#4338CA"
SIDEBAR_WIDTH = 280

BACKEND_URL = os.getenv("JARVIS_BACKEND", "http://127.0.0.1:8000")
WAKE_WORD = "Hey Jarvis"


class WakeWordListener(QThread):
    """Listens for the wake phrase "Hey Jarvis" using Whisper locally."""

    wake = Signal()

    def __init__(self, wake_phrase: str = WAKE_WORD, samplerate: int = 16000):
        super().__init__()
        self.wake_phrase = wake_phrase.lower()
        self.samplerate = samplerate
        self.running = True
        self.model = WhisperModel("tiny", device="cpu", compute_type="int8")

    def stop(self) -> None:
        self.running = False

    def run(self) -> None:  # pragma: no cover - interacts with hardware
        chunk_sec = 1.0
        buf = np.zeros(int(self.samplerate * 3), dtype=np.float32)
        while self.running:
            audio = sd.rec(
                int(chunk_sec * self.samplerate),
                samplerate=self.samplerate,
                channels=1,
                dtype="float32",
            )
            sd.wait()
            audio = audio[:, 0]
            L = len(audio)
            if L >= len(buf):
                buf = audio[-len(buf) :]
            else:
                buf = np.roll(buf, -L)
                buf[-L:] = audio

            if np.max(np.abs(buf)) < 0.01:
                continue

            segments, _ = self.model.transcribe(buf, beam_size=1, vad_filter=False)
            text = "".join(seg.text for seg in segments).strip().lower()
            if text and self.wake_phrase in text:
                self.wake.emit()
                time.sleep(2.0)  # debounce


class ConversationWorker(QThread):
    """Handles the record/send/play conversation loop."""

    message = Signal(str, str)  # speaker, text
    finished = Signal()

    def __init__(self, backend_url: str = BACKEND_URL, samplerate: int = 16000, session_id: Optional[str] = None):
        super().__init__()
        self.backend = backend_url
        self.samplerate = samplerate
        self.running = True
        self.session_id = session_id or str(uuid.uuid4())
        self.model = WhisperModel("tiny", device="cpu", compute_type="int8")

    # ------------------------------------------------------------------
    def record_until_silence(self):  # pragma: no cover - interacts with hardware
        silence_limit = 7.0
        chunk = 0.5
        silence = 0.0
        frames = []
        with sd.InputStream(samplerate=self.samplerate, channels=1) as stream:
            while True:
                data, _ = stream.read(int(self.samplerate * chunk))
                vol = float(np.max(np.abs(data)))
                frames.append(data)
                if vol < 0.01:
                    silence += chunk
                else:
                    silence = 0.0
                if silence >= silence_limit:
                    break
        audio = np.concatenate(frames, axis=0)
        if np.max(np.abs(audio)) < 0.01:
            return None
        return audio[:, 0]

    # ------------------------------------------------------------------
    def run(self) -> None:  # pragma: no cover - interacts with hardware
        try:
            while self.running:
                audio = self.record_until_silence()
                if audio is None:
                    break

                segments, _ = self.model.transcribe(audio, beam_size=1, vad_filter=True)
                transcript = "".join(seg.text for seg in segments).strip()
                if not transcript:
                    continue

                resp = httpx.post(
                    f"{self.backend}/assistant/command",
                    json={"text": transcript, "channel": "voice", "push_to_talk": True},
                    timeout=60,
                )
                resp.raise_for_status()
                data = resp.json()

                self.message.emit("Du", transcript)
                self.message.emit("Jarvis", data.get("text", ""))
        finally:
            self.finished.emit()


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Jarvis Desktop")
        self.resize(900, 600)
        self.worker: ConversationWorker | None = None
        self.wake_listener: WakeWordListener | None = None
        self.session_id = str(uuid.uuid4())

        self.setup_ui()

    # ------------------------------------------------------------------
    def setup_ui(self) -> None:
        self.setStyleSheet(f"background-color: {BG_COLOR}; color: white;")

        sidebar = QFrame()
        sidebar.setFixedWidth(SIDEBAR_WIDTH)
        sidebar.setStyleSheet(f"background-color: {ELEMENT_COLOR}; color: white;")
        side_layout = QVBoxLayout(sidebar)
        title = QLabel("Jarvis")
        title.setStyleSheet(f"font-size:24px; color:{ACCENT_COLOR};")
        side_layout.addWidget(title)
        nav = QListWidget()
        nav.addItem(QListWidgetItem("Dashboard"))
        side_layout.addWidget(nav)
        side_layout.addStretch()
        self.chk_always = QCheckBox("Immer an")
        side_layout.addWidget(self.chk_always)
        self.btn_speak = QPushButton("Sprechen")
        side_layout.addWidget(self.btn_speak)

        self.chk_always.stateChanged.connect(self.on_always_changed)
        self.btn_speak.clicked.connect(self.start_conversation)

        main_area = QFrame()
        main_layout = QHBoxLayout(main_area)

        chat_frame = QFrame()
        chat_frame.setStyleSheet(f"background-color:{ELEMENT_COLOR};")
        chat_layout = QVBoxLayout(chat_frame)
        chat_label = QLabel("Unterhaltung")
        chat_label.setStyleSheet("font-size:18px;")
        chat_layout.addWidget(chat_label)
        self.conversation = QTextEdit()
        self.conversation.setReadOnly(True)
        chat_layout.addWidget(self.conversation)

        dash_frame = QFrame()
        dash_frame.setFixedWidth(250)
        dash_layout = QVBoxLayout(dash_frame)
        dash_title = QLabel("Dashboard")
        dash_title.setStyleSheet("font-size:18px;")
        dash_layout.addWidget(dash_title)
        for name in ["Ungelesene E-Mails", "Heutige Termine", "Notizen"]:
            box = QFrame()
            box.setStyleSheet(
                f"background-color:{ELEMENT_COLOR}; border:1px solid {ACCENT_COLOR};"
            )
            box.setMinimumHeight(60)
            bl = QVBoxLayout(box)
            bl.addWidget(QLabel(name))
            dash_layout.addWidget(box)
        dash_layout.addStretch()

        main_layout.addWidget(chat_frame, 1)
        main_layout.addWidget(dash_frame)

        container = QWidget()
        c_layout = QHBoxLayout(container)
        c_layout.setContentsMargins(0, 0, 0, 0)
        c_layout.addWidget(sidebar)
        c_layout.addWidget(main_area, 1)
        self.setCentralWidget(container)

    # ------------------------------------------------------------------
    def append_message(self, speaker: str, text: str) -> None:
        self.conversation.append(f"<b>{speaker}:</b> {text}")

    # ------------------------------------------------------------------
    def on_always_changed(self, state: int) -> None:
        if state == Qt.Checked:
            self.start_wake_listener()
        else:
            self.stop_wake_listener()

    # ------------------------------------------------------------------
    def start_wake_listener(self) -> None:
        if self.wake_listener and self.wake_listener.isRunning():
            return
        self.wake_listener = WakeWordListener()
        self.wake_listener.wake.connect(self.start_conversation)
        self.wake_listener.start()

    def stop_wake_listener(self) -> None:
        if self.wake_listener:
            self.wake_listener.stop()
            self.wake_listener.wait()
            self.wake_listener = None

    # ------------------------------------------------------------------
    def start_conversation(self) -> None:
        if self.worker and self.worker.isRunning():
            return
        self.stop_wake_listener()
        self.worker = ConversationWorker(session_id=self.session_id)
        self.worker.message.connect(self.append_message)
        self.worker.finished.connect(self.on_conversation_finished)
        self.worker.start()

    def on_conversation_finished(self) -> None:
        self.worker = None
        if self.chk_always.isChecked():
            self.start_wake_listener()


def main() -> None:  # pragma: no cover - GUI launcher
    app = QApplication(sys.argv)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":  # pragma: no cover
    main()


