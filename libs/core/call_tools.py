from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass
class CallStartResult:
    call_id: str
    status: str


@dataclass
class CallStatus:
    call_id: str
    status: str


class CallTool(Protocol):
    def start(self, to_number: str, caller_id: str) -> CallStartResult:
        ...

    def status(self, call_id: str) -> CallStatus:
        ...

    def get_transcript(self, call_id: str) -> str:
        ...
