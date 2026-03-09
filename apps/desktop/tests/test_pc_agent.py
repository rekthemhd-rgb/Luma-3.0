from __future__ import annotations

from pathlib import Path
import sys
import types

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

if "pynput" not in sys.modules:
    pynput_mod = types.ModuleType("pynput")
    keyboard_mod = types.ModuleType("pynput.keyboard")
    mouse_mod = types.ModuleType("pynput.mouse")

    class _FakeKeyboardController:
        def type(self, _text: str) -> None:
            return

        def press(self, _key) -> None:  # noqa: ANN001
            return

        def release(self, _key) -> None:  # noqa: ANN001
            return

    class _FakeMouseController:
        def __init__(self) -> None:
            self.position = (0, 0)

        def click(self, _button) -> None:  # noqa: ANN001
            return

    class _FakeKey:
        ctrl = "ctrl"
        alt = "alt"
        shift = "shift"
        cmd = "cmd"
        enter = "enter"
        esc = "esc"
        tab = "tab"
        space = "space"
        backspace = "backspace"
        delete = "delete"
        up = "up"
        down = "down"
        left = "left"
        right = "right"
        home = "home"
        end = "end"
        page_up = "page_up"
        page_down = "page_down"

    class _FakeButton:
        left = "left"
        right = "right"

    keyboard_mod.Controller = _FakeKeyboardController
    keyboard_mod.Key = _FakeKey
    mouse_mod.Controller = _FakeMouseController
    mouse_mod.Button = _FakeButton
    pynput_mod.keyboard = keyboard_mod
    pynput_mod.mouse = mouse_mod
    sys.modules["pynput"] = pynput_mod
    sys.modules["pynput.keyboard"] = keyboard_mod
    sys.modules["pynput.mouse"] = mouse_mod

from apps.desktop import pc_agent


def test_launch_app_uses_startfile_for_existing_path(monkeypatch, tmp_path):
    target = tmp_path / "demo.txt"
    target.write_text("ok", encoding="utf-8")
    called: dict[str, str] = {}

    def _fake_startfile(path: str) -> None:
        called["path"] = path

    monkeypatch.setattr(pc_agent.os, "startfile", _fake_startfile, raising=False)

    result = pc_agent._execute_action("launch_app", {"path": str(target)})

    assert result["status"] == "executed"
    assert result["action"] == "launch_app"
    assert result["mode"] == "path"
    assert called["path"] == str(target)


def test_launch_app_uses_subprocess_for_command(monkeypatch):
    calls: dict[str, object] = {}

    class DummyProc:
        pid = 4321

    def _fake_popen(command, cwd=None):  # noqa: ANN001
        calls["command"] = command
        calls["cwd"] = cwd
        return DummyProc()

    monkeypatch.setattr(pc_agent.subprocess, "Popen", _fake_popen)
    monkeypatch.delattr(pc_agent.os, "startfile", raising=False)

    result = pc_agent._execute_action("launch_app", {"command": "notepad.exe", "args": ["/A"]})

    assert result["status"] == "executed"
    assert result["pid"] == 4321
    assert calls["command"] == ["notepad.exe", "/A"]


def test_terminate_process_requires_pid_or_name():
    with pytest.raises(ValueError):
        pc_agent._execute_action("terminate_process", {})


def test_terminate_process_executes_taskkill(monkeypatch):
    calls: dict[str, object] = {}

    class DummyCompleted:
        returncode = 0
        stdout = "SUCCESS: Sent termination signal."
        stderr = ""

    def _fake_run(cmd, capture_output=None, text=None, timeout=None):  # noqa: ANN001
        calls["cmd"] = cmd
        return DummyCompleted()

    monkeypatch.setattr(pc_agent.subprocess, "run", _fake_run)

    result = pc_agent._execute_action("terminate_process", {"pid": 1234, "force": True})

    assert result["status"] == "executed"
    assert result["pid"] == 1234
    assert calls["cmd"] == ["taskkill", "/F", "/PID", "1234"]


def test_pc_state_includes_process_context(monkeypatch):
    monkeypatch.setattr(pc_agent.mouse, "position", (11, 22))
    monkeypatch.setattr(pc_agent, "_foreground_process_info", lambda: (55, "Code.exe"))

    state = pc_agent._pc_state()

    assert state["status"] == "ok"
    assert state["pointer"] == {"x": 11, "y": 22}
    assert state["foreground_pid"] == 55
    assert state["foreground_process_name"] == "Code.exe"
    assert isinstance(state["captured_at_unix"], int)
