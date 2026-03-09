from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

logger = logging.getLogger("jarvis.deskcam.pointer")


@dataclass(frozen=True)
class Calibration:
    x_min: float = 0.0
    y_min: float = 0.0
    x_max: float = 1.0
    y_max: float = 1.0

    def clamp(self) -> "Calibration":
        return Calibration(
            x_min=max(0.0, min(1.0, self.x_min)),
            y_min=max(0.0, min(1.0, self.y_min)),
            x_max=max(0.0, min(1.0, self.x_max)),
            y_max=max(0.0, min(1.0, self.y_max)),
        )

    def to_dict(self) -> dict[str, float]:
        return {
            "x_min": self.x_min,
            "y_min": self.y_min,
            "x_max": self.x_max,
            "y_max": self.y_max,
        }


@dataclass(frozen=True)
class PointerConfig:
    color: str = "green"
    min_area: int = 30
    smoothing: float = 0.35
    stable_radius: float = 0.02
    hold_ms: int = 900
    cooldown_ms: int = 700


@dataclass
class PointerState:
    x: float | None
    y: float | None
    active: bool
    tap: bool
    updated_at: datetime

    def to_dict(self) -> dict[str, float | bool | None | str]:
        return {
            "x": self.x,
            "y": self.y,
            "active": self.active,
            "tap": self.tap,
            "updated_at": self.updated_at.isoformat(),
        }


class PointerTracker:
    def __init__(self, config: PointerConfig, calibration: Calibration) -> None:
        self._config = config
        self._calibration = calibration.clamp()
        self._last_position: tuple[float, float] | None = None
        self._stable_since: datetime | None = None
        self._last_tap: datetime | None = None

    @property
    def calibration(self) -> Calibration:
        return self._calibration

    def update_calibration(self, calibration: Calibration) -> None:
        self._calibration = calibration.clamp()

    def update(self, frame: np.ndarray, now: datetime) -> PointerState:
        detection = self._detect_point(frame)
        if detection is None:
            self._stable_since = None
            self._last_position = None
            return PointerState(x=None, y=None, active=False, tap=False, updated_at=now)

        x_norm, y_norm = self._normalize(detection, frame.shape[1], frame.shape[0])
        x_smoothed, y_smoothed = self._smooth(x_norm, y_norm)
        tap = self._check_tap(x_smoothed, y_smoothed, now)
        return PointerState(x=x_smoothed, y=y_smoothed, active=True, tap=tap, updated_at=now)

    def _detect_point(self, frame: np.ndarray) -> tuple[int, int] | None:
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        mask = self._build_mask(hsv)
        mask = cv2.medianBlur(mask, 5)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            return None
        largest = max(contours, key=cv2.contourArea)
        area = cv2.contourArea(largest)
        if area < self._config.min_area:
            return None
        moments = cv2.moments(largest)
        if moments["m00"] == 0:
            return None
        cx = int(moments["m10"] / moments["m00"])
        cy = int(moments["m01"] / moments["m00"])
        return cx, cy

    def _build_mask(self, hsv: np.ndarray) -> np.ndarray:
        if self._config.color.lower() == "red":
            lower1 = np.array([0, 140, 180])
            upper1 = np.array([10, 255, 255])
            lower2 = np.array([170, 140, 180])
            upper2 = np.array([180, 255, 255])
            mask1 = cv2.inRange(hsv, lower1, upper1)
            mask2 = cv2.inRange(hsv, lower2, upper2)
            return cv2.bitwise_or(mask1, mask2)
        lower = np.array([40, 80, 180])
        upper = np.array([90, 255, 255])
        return cv2.inRange(hsv, lower, upper)

    def _normalize(self, point: tuple[int, int], width: int, height: int) -> tuple[float, float]:
        x_min = self._calibration.x_min * width
        y_min = self._calibration.y_min * height
        x_max = self._calibration.x_max * width
        y_max = self._calibration.y_max * height
        span_x = max(1.0, x_max - x_min)
        span_y = max(1.0, y_max - y_min)
        x = (point[0] - x_min) / span_x
        y = (point[1] - y_min) / span_y
        return max(0.0, min(1.0, x)), max(0.0, min(1.0, y))

    def _smooth(self, x: float, y: float) -> tuple[float, float]:
        if self._last_position is None:
            self._last_position = (x, y)
            return x, y
        alpha = self._config.smoothing
        last_x, last_y = self._last_position
        smoothed_x = last_x * (1 - alpha) + x * alpha
        smoothed_y = last_y * (1 - alpha) + y * alpha
        self._last_position = (smoothed_x, smoothed_y)
        return smoothed_x, smoothed_y

    def _check_tap(self, x: float, y: float, now: datetime) -> bool:
        if self._last_position is None:
            self._stable_since = now
            return False
        last_x, last_y = self._last_position
        distance = ((x - last_x) ** 2 + (y - last_y) ** 2) ** 0.5
        if distance > self._config.stable_radius:
            self._stable_since = now
            return False
        if self._stable_since is None:
            self._stable_since = now
            return False
        held_ms = (now - self._stable_since).total_seconds() * 1000
        if held_ms < self._config.hold_ms:
            return False
        if self._last_tap is not None:
            since_last = (now - self._last_tap).total_seconds() * 1000
            if since_last < self._config.cooldown_ms:
                return False
        self._last_tap = now
        self._stable_since = now
        return True


def load_calibration(path: str | None) -> Calibration:
    if not path:
        return Calibration()
    calibration_path = Path(path)
    if not calibration_path.exists():
        return Calibration()
    try:
        data = json.loads(calibration_path.read_text())
    except (json.JSONDecodeError, OSError):
        logger.warning("Failed to read calibration file: %s", calibration_path)
        return Calibration()
    return Calibration(
        x_min=float(data.get("x_min", 0.0)),
        y_min=float(data.get("y_min", 0.0)),
        x_max=float(data.get("x_max", 1.0)),
        y_max=float(data.get("y_max", 1.0)),
    ).clamp()


def save_calibration(path: str | None, calibration: Calibration) -> None:
    if not path:
        return
    calibration_path = Path(path)
    calibration_path.parent.mkdir(parents=True, exist_ok=True)
    calibration_path.write_text(json.dumps(calibration.clamp().to_dict(), indent=2))

