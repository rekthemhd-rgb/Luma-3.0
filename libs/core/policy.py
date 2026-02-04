from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class PolicyDecision:
    allowed: bool
    reason: str | None = None


def evaluate_step(step: dict[str, Any], confirmed: bool) -> PolicyDecision:
    if step.get("requires_confirmation") and not confirmed:
        return PolicyDecision(allowed=False, reason="Confirmation required for critical step")
    return PolicyDecision(allowed=True)
