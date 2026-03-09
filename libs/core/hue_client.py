from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx


@dataclass
class HueBridge:
    id: str | None
    ip: str


@dataclass
class HueLight:
    id: str
    name: str
    is_on: bool
    brightness: int | None


@dataclass
class HueScene:
    id: str
    name: str


class HueClient:
    def __init__(self, bridge_ip: str, username: str):
        self._bridge_ip = bridge_ip
        self._username = username

    def _base(self) -> str:
        return f"http://{self._bridge_ip}/api/{self._username}"

    @staticmethod
    def discover() -> list[HueBridge]:
        response = httpx.get("https://discovery.meethue.com/", timeout=10)
        response.raise_for_status()
        bridges = []
        for item in response.json():
            bridges.append(HueBridge(id=item.get("id"), ip=item.get("internalipaddress")))
        return bridges

    @staticmethod
    def create_user(bridge_ip: str, app_name: str = "jarvis") -> str:
        response = httpx.post(
            f"http://{bridge_ip}/api",
            json={"devicetype": f"{app_name}#server"},
            timeout=10,
        )
        response.raise_for_status()
        payload = response.json()[0]
        if "error" in payload:
            raise RuntimeError(payload["error"].get("description", "Hue link button not pressed"))
        return payload.get("success", {}).get("username", "")

    def list_lights(self) -> list[HueLight]:
        response = httpx.get(f"{self._base()}/lights", timeout=10)
        response.raise_for_status()
        data = response.json()
        lights: list[HueLight] = []
        for light_id, light in data.items():
            state = light.get("state", {})
            lights.append(
                HueLight(
                    id=str(light_id),
                    name=light.get("name", f"Light {light_id}"),
                    is_on=bool(state.get("on")),
                    brightness=state.get("bri"),
                )
            )
        return lights

    def list_scenes(self) -> list[HueScene]:
        response = httpx.get(f"{self._base()}/scenes", timeout=10)
        response.raise_for_status()
        data = response.json()
        scenes: list[HueScene] = []
        for scene_id, scene in data.items():
            scenes.append(HueScene(id=str(scene_id), name=scene.get("name", "Scene")))
        return scenes

    def set_light_state(self, light_id: str, on: bool) -> Any:
        response = httpx.put(
            f"{self._base()}/lights/{light_id}/state",
            json={"on": on},
            timeout=10,
        )
        response.raise_for_status()
        return response.json()

    def activate_scene(self, scene_id: str) -> Any:
        response = httpx.put(
            f"{self._base()}/groups/0/action",
            json={"scene": scene_id},
            timeout=10,
        )
        response.raise_for_status()
        return response.json()
