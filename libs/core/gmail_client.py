from __future__ import annotations

import httpx
import base64

from .email_tools import EmailDraft, EmailMessage


class GmailClient:
    def __init__(self, access_token: str):
        self._token = access_token

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"}

    def search(self, query: str, max_results: int = 10) -> list[EmailMessage]:
        url = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
        results: list[EmailMessage] = []
        next_page_token: str | None = None
        page_size = 500 if max_results > 500 else max(1, max_results)
        while len(results) < max_results:
            params = {"q": query, "maxResults": page_size}
            if next_page_token:
                params["pageToken"] = next_page_token
            response = httpx.get(url, params=params, headers=self._headers(), timeout=10)
            response.raise_for_status()
            payload = response.json()
            batch = payload.get("messages", [])
            if not batch:
                break
            for message in batch:
                message_id = message.get("id")
                if not message_id:
                    continue
                try:
                    msg = self.read(message_id)
                except Exception:
                    continue
                results.append(msg)
                if len(results) >= max_results:
                    break
            next_page_token = payload.get("nextPageToken")
            if not next_page_token:
                break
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
            headers=headers,
            label_ids=payload.get("labelIds", []),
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
                    headers=headers,
                    label_ids=message.get("labelIds", []),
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


    def archive_message(self, message_id: str) -> None:
        url = f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{message_id}/modify"
        payload = {"removeLabelIds": ["INBOX"]}
        response = httpx.post(url, headers=self._headers(), json=payload, timeout=10)
        response.raise_for_status()

    def trash_message(self, message_id: str) -> None:
        url = f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{message_id}/trash"
        response = httpx.post(url, headers=self._headers(), timeout=10)
        response.raise_for_status()

    def mark_read(self, message_id: str) -> None:
        url = f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{message_id}/modify"
        payload = {"removeLabelIds": ["UNREAD"]}
        response = httpx.post(url, headers=self._headers(), json=payload, timeout=10)
        response.raise_for_status()


def _build_raw_message(to: list[str], subject: str, body: str) -> str:
    raw = "\r\n".join([f"To: {', '.join(to)}", f"Subject: {subject}", "", body])
    return _base64_urlsafe(raw)


def _base64_urlsafe(data: str) -> str:
    return base64.urlsafe_b64encode(data.encode("utf-8")).decode("utf-8")
