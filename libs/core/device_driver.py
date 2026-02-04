from __future__ import annotations

import os
import random
import time

from . import models

CRITICAL_CAPABILITIES = {"lock", "alarm"}


def simulate_action(device: models.Device, capability: str, state: dict) -> dict:
    delay_ms = int(os.getenv("DEVICE_DRIVER_DELAY_MS", "150"))
    error_rate = float(os.getenv("DEVICE_DRIVER_ERROR_RATE", "0.05"))

    time.sleep(delay_ms / 1000)
    if random.random() < error_rate:
        raise RuntimeError("Device driver error")

    current_state = device.state or {}
    current_state[capability] = state
    return current_state


def is_critical(capability: str) -> bool:
    return capability in CRITICAL_CAPABILITIES
