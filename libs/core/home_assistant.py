from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx


@dataclass
class HomeAssistantEntity:
    entity_id: str
    state: str
    attributes: dict[str, Any]


class HomeAssistantClient:
    def __init__(self, base_url: str, token: str) -> None:
        self._base_url = base_url.rstrip("/")
        self._token = token

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"}

    def list_entities(self) -> list[HomeAssistantEntity]:
        response = httpx.get(f"{self._base_url}/api/states", headers=self._headers(), timeout=10)
        response.raise_for_status()
        return [
            HomeAssistantEntity(
                entity_id=item.get("entity_id", ""),
                state=item.get("state", ""),
                attributes=item.get("attributes", {}),
            )
            for item in response.json()
        ]

    def get_state(self, entity_id: str) -> HomeAssistantEntity:
        response = httpx.get(
            f"{self._base_url}/api/states/{entity_id}",
            headers=self._headers(),
            timeout=10,
        )
        response.raise_for_status()
        data = response.json()
        return HomeAssistantEntity(
            entity_id=data.get("entity_id", entity_id),
            state=data.get("state", ""),
            attributes=data.get("attributes", {}),
        )

    def call_service(self, domain: str, service: str, payload: dict[str, Any]) -> dict[str, Any]:
        response = httpx.post(
            f"{self._base_url}/api/services/{domain}/{service}",
            headers=self._headers(),
            json=payload,
            timeout=10,
        )
        response.raise_for_status()
        return {"status": "ok"}

    def websocket_connect(self) -> str:
        return f"{self._base_url.replace('http', 'ws')}/api/websocket"
