from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass
class EmailMessage:
    id: str
    thread_id: str
    subject: str
    snippet: str
    from_email: str
    to: list[str]
    received_at: str


@dataclass
class EmailDraft:
    id: str
    to: list[str]
    subject: str


class EmailTool(Protocol):
    def search(self, query: str) -> list[EmailMessage]:
        ...

    def read(self, message_id: str) -> EmailMessage:
        ...

    def thread(self, thread_id: str) -> list[EmailMessage]:
        ...

    def create_draft(self, to: list[str], subject: str, body: str) -> EmailDraft:
        ...

    def send_draft(self, draft_id: str) -> None:
        ...
