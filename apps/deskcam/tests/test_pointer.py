from __future__ import annotations

from datetime import datetime, timedelta

import numpy as np

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from apps.deskcam.app.pointer import Calibration, PointerConfig, PointerTracker


def _frame_with_green_dot(x: int, y: int, size: int = 6) -> np.ndarray:
    frame = np.zeros((100, 100, 3), dtype=np.uint8)
    y_min = max(0, y - size)
    y_max = min(frame.shape[0], y + size)
    x_min = max(0, x - size)
    x_max = min(frame.shape[1], x + size)
    frame[y_min:y_max, x_min:x_max] = [0, 255, 0]
    return frame


def test_pointer_tracker_detects_position():
    tracker = PointerTracker(PointerConfig(min_area=5), Calibration())
    frame = _frame_with_green_dot(60, 40)
    state = tracker.update(frame, datetime.utcnow())

    assert state.active is True
    assert state.x is not None and 0.55 < state.x < 0.7
    assert state.y is not None and 0.35 < state.y < 0.55


def test_pointer_tracker_tap_trigger():
    tracker = PointerTracker(PointerConfig(min_area=5, hold_ms=200, cooldown_ms=500), Calibration())
    frame = _frame_with_green_dot(50, 50)
    start = datetime.utcnow()
    state = tracker.update(frame, start)
    assert state.tap is False

    state = tracker.update(frame, start + timedelta(milliseconds=250))
    assert state.tap is True

    state = tracker.update(frame, start + timedelta(milliseconds=350))
    assert state.tap is False
