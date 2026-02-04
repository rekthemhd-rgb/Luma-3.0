from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

import httpx


@dataclass
class AlexaCommandResult:
    status: str
    request_id: str | None = None
    detail: str | None = None
    payload: dict[str, Any] | None = None


class AlexaTool(Protocol):
    def execute(self, command: str, parameters: dict[str, Any]) -> AlexaCommandResult:
        ...


class AlexaProxyClient:
    def __init__(
        self,
        base_url: str,
        token: str | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._token = token
        self._client = http_client

    def execute(self, command: str, parameters: dict[str, Any]) -> AlexaCommandResult:
        payload = {"command": command, "parameters": parameters}
        headers = {}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        if self._client:
            response = self._client.post("/execute", json=payload, headers=headers, timeout=10)
        else:
            response = httpx.post(
                f"{self._base_url}/execute",
                json=payload,
                headers=headers,
                timeout=10,
            )
        response.raise_for_status()
        data = response.json() or {}
        return AlexaCommandResult(
            status=data.get("status", "ok"),
            request_id=data.get("request_id"),
            detail=data.get("detail"),
            payload=data.get("payload"),
        )
