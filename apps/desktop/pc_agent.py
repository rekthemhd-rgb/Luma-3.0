from __future__ import annotations

import argparse
import csv
import json
import os
import shlex
import socket
import subprocess
import time
import webbrowser
import ctypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from pynput.keyboard import Controller as KeyboardController, Key
from pynput.mouse import Button, Controller as MouseController

mouse = MouseController()
keyboard = KeyboardController()


def _allowed_actions() -> set[str]:
    raw = str(
        os.getenv(
            "PC_AGENT_ALLOWED_ACTIONS",
            "move,click,type,hotkey,open_url,wait,launch_app,terminate_process",
        )
    ).strip()
    return {part.strip().lower() for part in raw.split(",") if part.strip()}


def _required_token() -> str:
    token = str(os.getenv("PC_AGENT_TOKEN", "")).strip()
    if not token:
        raise RuntimeError("PC_AGENT_TOKEN is required")
    return token


def _json_response(handler: BaseHTTPRequestHandler, status_code: int, payload: dict[str, Any]) -> None:
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    handler.send_response(status_code)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _key_from_name(name: str) -> Key | str:
    mapping = {
        "ctrl": Key.ctrl,
        "control": Key.ctrl,
        "alt": Key.alt,
        "shift": Key.shift,
        "cmd": Key.cmd,
        "enter": Key.enter,
        "esc": Key.esc,
        "tab": Key.tab,
        "space": Key.space,
        "backspace": Key.backspace,
        "delete": Key.delete,
        "up": Key.up,
        "down": Key.down,
        "left": Key.left,
        "right": Key.right,
        "home": Key.home,
        "end": Key.end,
        "pageup": Key.page_up,
        "pagedown": Key.page_down,
    }
    key = str(name or "").strip().lower()
    if key in mapping:
        return mapping[key]
    if len(key) == 1:
        return key
    return key


def _execute_action(action: str, params: dict[str, Any]) -> dict[str, Any]:
    action_norm = str(action or "").strip().lower()
    if action_norm == "move":
        x = int(params.get("x"))
        y = int(params.get("y"))
        mouse.position = (x, y)
        return {"status": "executed", "action": "move", "x": x, "y": y}

    if action_norm == "click":
        button_raw = str(params.get("button", "left")).strip().lower()
        count = max(1, min(3, int(params.get("count", 1))))
        button = Button.left if button_raw == "left" else Button.right
        for _ in range(count):
            mouse.click(button)
            time.sleep(0.03)
        return {"status": "executed", "action": "click", "button": button_raw, "count": count}

    if action_norm == "type":
        text = str(params.get("text", ""))
        if not text:
            raise ValueError("Missing text")
        keyboard.type(text)
        return {"status": "executed", "action": "type", "chars": len(text)}

    if action_norm == "hotkey":
        keys = params.get("keys")
        if not isinstance(keys, list) or not keys:
            raise ValueError("Missing keys")
        parsed = [_key_from_name(str(item)) for item in keys]
        for key in parsed:
            keyboard.press(key)
        for key in reversed(parsed):
            keyboard.release(key)
        return {"status": "executed", "action": "hotkey", "keys": [str(item) for item in keys]}

    if action_norm == "open_url":
        url = str(params.get("url", "")).strip()
        if not (url.startswith("http://") or url.startswith("https://")):
            raise ValueError("URL must start with http:// or https://")
        webbrowser.open(url)
        return {"status": "executed", "action": "open_url", "url": url}

    if action_norm == "wait":
        ms = max(0, min(60000, int(params.get("ms", 250))))
        time.sleep(ms / 1000.0)
        return {"status": "executed", "action": "wait", "ms": ms}

    if action_norm == "launch_app":
        return _launch_app(params)

    if action_norm == "terminate_process":
        return _terminate_process(params)

    raise ValueError(f"Unsupported action: {action_norm}")


def _pc_state() -> dict[str, Any]:
    x, y = mouse.position
    width = None
    height = None
    foreground_title = None
    try:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        width = int(user32.GetSystemMetrics(0))
        height = int(user32.GetSystemMetrics(1))
        hwnd = user32.GetForegroundWindow()
        if hwnd:
            buffer = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, buffer, 512)
            foreground_title = str(buffer.value or "").strip() or None
    except Exception:
        pass
    foreground_pid, foreground_process_name = _foreground_process_info()
    return {
        "status": "ok",
        "host": socket.gethostname(),
        "platform": os.name,
        "pointer": {"x": int(x), "y": int(y)},
        "screen": {"width": width, "height": height},
        "foreground_window_title": foreground_title,
        "foreground_pid": foreground_pid,
        "foreground_process_name": foreground_process_name,
        "captured_at_unix": int(time.time()),
    }


def _launch_app(params: dict[str, Any]) -> dict[str, Any]:
    path = str(params.get("path", "")).strip()
    command = str(params.get("command", "")).strip()
    args_raw = params.get("args")
    wait_ms = max(0, min(30000, int(params.get("wait_ms", 0) or 0)))

    command_parts: list[str] = []
    launch_kind = None
    if path:
        launch_kind = "path"
        if not os.path.exists(path):
            raise ValueError("Path does not exist")
        if hasattr(os, "startfile"):
            os.startfile(path)  # type: ignore[attr-defined]
            if wait_ms > 0:
                time.sleep(wait_ms / 1000.0)
            return {"status": "executed", "action": "launch_app", "mode": launch_kind, "path": path}
        command_parts = [path]
    elif command:
        launch_kind = "command"
        command_parts = shlex.split(command, posix=False)
    else:
        raise ValueError("Missing path or command")

    if isinstance(args_raw, list):
        command_parts.extend([str(item) for item in args_raw if str(item).strip()])
    if not command_parts:
        raise ValueError("Nothing to launch")

    proc = subprocess.Popen(command_parts, cwd=os.getcwd())  # noqa: S603
    if wait_ms > 0:
        time.sleep(wait_ms / 1000.0)
    return {
        "status": "executed",
        "action": "launch_app",
        "mode": launch_kind,
        "command": command_parts,
        "pid": int(proc.pid),
    }


def _terminate_process(params: dict[str, Any]) -> dict[str, Any]:
    if os.name != "nt":
        raise ValueError("terminate_process currently supports Windows only")
    force = bool(params.get("force", True))
    pid_raw = params.get("pid")
    name = str(params.get("name", "")).strip()

    cmd = ["taskkill"]
    if force:
        cmd.append("/F")
    if pid_raw is not None:
        pid = int(pid_raw)
        if pid <= 0:
            raise ValueError("Invalid pid")
        cmd.extend(["/PID", str(pid)])
    elif name:
        cmd.extend(["/IM", name])
    else:
        raise ValueError("Missing pid or name")

    completed = subprocess.run(cmd, capture_output=True, text=True, timeout=10)  # noqa: S603
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "taskkill failed").strip()
        raise ValueError(detail)
    return {
        "status": "executed",
        "action": "terminate_process",
        "pid": int(pid_raw) if pid_raw is not None else None,
        "name": name or None,
        "force": force,
    }


def _foreground_process_info() -> tuple[int | None, str | None]:
    if os.name != "nt":
        return None, None
    try:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None, None
        pid_ref = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_ref))
        pid = int(pid_ref.value or 0)
        if pid <= 0:
            return None, None
        name = _process_name_from_pid(pid)
        return pid, name
    except Exception:
        return None, None


def _process_name_from_pid(pid: int) -> str | None:
    try:
        completed = subprocess.run(  # noqa: S603
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except Exception:
        return None
    if completed.returncode != 0 or not completed.stdout.strip():
        return None
    reader = csv.reader([completed.stdout.strip().splitlines()[0]])
    row = next(reader, [])
    if not row:
        return None
    name = str(row[0]).strip()
    if not name or name.upper() == "INFO: NO TASKS ARE RUNNING WHICH MATCH THE SPECIFIED CRITERIA.":
        return None
    return name


class PcAgentHandler(BaseHTTPRequestHandler):
    server_version = "JarvisPcAgent/1.0"

    def do_GET(self) -> None:  # noqa: N802
        token = self.headers.get("X-Agent-Token", "").strip()
        if token != self.server.required_token:  # type: ignore[attr-defined]
            _json_response(self, 401, {"detail": "Invalid token"})
            return
        if self.path == "/health":
            _json_response(self, 200, {"status": "ok"})
            return
        if self.path == "/state":
            _json_response(self, 200, _pc_state())
            return
        _json_response(self, 404, {"detail": "Not found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/execute":
            _json_response(self, 404, {"detail": "Not found"})
            return
        token = self.headers.get("X-Agent-Token", "").strip()
        if token != self.server.required_token:  # type: ignore[attr-defined]
            _json_response(self, 401, {"detail": "Invalid token"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            _json_response(self, 400, {"detail": "Invalid JSON"})
            return
        action = str((payload or {}).get("action") or "").strip().lower()
        params = (payload or {}).get("params") if isinstance((payload or {}).get("params"), dict) else {}
        if action not in self.server.allowed_actions:  # type: ignore[attr-defined]
            _json_response(self, 403, {"detail": f"Action not allowed: {action}"})
            return
        try:
            result = _execute_action(action, params)
        except Exception as exc:  # noqa: BLE001
            _json_response(self, 400, {"detail": str(exc)})
            return
        _json_response(self, 200, result)

    def log_message(self, fmt: str, *args: object) -> None:  # noqa: A003
        return


def main() -> None:
    parser = argparse.ArgumentParser(description="Jarvis local PC control agent")
    parser.add_argument("--host", default=os.getenv("PC_AGENT_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("PC_AGENT_PORT", "8765")))
    args = parser.parse_args()

    required_token = _required_token()
    allowed = _allowed_actions()
    server = ThreadingHTTPServer((args.host, args.port), PcAgentHandler)
    server.required_token = required_token  # type: ignore[attr-defined]
    server.allowed_actions = allowed  # type: ignore[attr-defined]
    print(f"PC agent listening on http://{args.host}:{args.port} (allowed: {','.join(sorted(allowed))})")
    server.serve_forever()


if __name__ == "__main__":
    main()
