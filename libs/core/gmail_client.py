from __future__ import annotations

import httpx
import base64

from .email_tools import EmailDraft, EmailMessage


class GmailClient:
    def __init__(self, access_token: str):
        self._token = access_token

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"}

    def search(self, query: str) -> list[EmailMessage]:
        url = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
        params = {"q": query, "maxResults": 10}
        response = httpx.get(url, params=params, headers=self._headers(), timeout=10)
        response.raise_for_status()
        messages = response.json().get("messages", [])
        results = []
        for message in messages:
            msg = self.read(message["id"])
            results.append(msg)
        return results

    def read(self, message_id: str) -> EmailMessage:
        url = f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{message_id}"
        response = httpx.get(url, headers=self._headers(), timeout=10)
        response.raise_for_status()
        payload = response.json()
        headers = {h["name"].lower(): h["value"] for h in payload.get("payload", {}).get("headers", [])}
        return EmailMessage(
            id=payload.get("id", message_id),
            thread_id=payload.get("threadId", message_id),
            subject=headers.get("subject", ""),
            snippet=payload.get("snippet", ""),
            from_email=headers.get("from", ""),
            to=headers.get("to", "").split(", ") if headers.get("to") else [],
            received_at=headers.get("date", ""),
        )

    def thread(self, thread_id: str) -> list[EmailMessage]:
        url = f"https://gmail.googleapis.com/gmail/v1/users/me/threads/{thread_id}"
        response = httpx.get(url, headers=self._headers(), timeout=10)
        response.raise_for_status()
        payload = response.json()
        results = []
        for message in payload.get("messages", []):
            headers = {h["name"].lower(): h["value"] for h in message.get("payload", {}).get("headers", [])}
            results.append(
                EmailMessage(
                    id=message.get("id", ""),
                    thread_id=payload.get("id", thread_id),
                    subject=headers.get("subject", ""),
                    snippet=message.get("snippet", ""),
                    from_email=headers.get("from", ""),
                    to=headers.get("to", "").split(", ") if headers.get("to") else [],
                    received_at=headers.get("date", ""),
                )
            )
        return results

    def create_draft(self, to: list[str], subject: str, body: str) -> EmailDraft:
        message = _build_raw_message(to, subject, body)
        url = "https://gmail.googleapis.com/gmail/v1/users/me/drafts"
        response = httpx.post(
            url,
            json={"message": {"raw": message}},
            headers=self._headers(),
            timeout=10,
        )
        response.raise_for_status()
        draft = response.json()
        return EmailDraft(id=draft.get("id", ""), to=to, subject=subject)

    def send_draft(self, draft_id: str) -> None:
        url = f"https://gmail.googleapis.com/gmail/v1/users/me/drafts/{draft_id}/send"
        response = httpx.post(url, headers=self._headers(), timeout=10)
        response.raise_for_status()


def _build_raw_message(to: list[str], subject: str, body: str) -> str:
    raw = "\r\n".join([f"To: {', '.join(to)}", f"Subject: {subject}", "", body])
    return _base64_urlsafe(raw)


def _base64_urlsafe(data: str) -> str:
    return base64.urlsafe_b64encode(data.encode("utf-8")).decode("utf-8")
