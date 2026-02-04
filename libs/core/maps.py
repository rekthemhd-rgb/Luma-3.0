from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import os
import urllib.parse

import httpx
from typing import Protocol


@dataclass
class RouteEstimate:
    duration_minutes: int
    distance_km: float | None = None
    summary: str | None = None


@dataclass
class RouteDetails:
    duration_minutes: int
    distance_km: float | None = None
    summary: str | None = None
    steps: list[str] | None = None


class MapsProvider(Protocol):
    def eta(self, origin: str, destination: str, mode: str, depart_at: datetime) -> RouteEstimate:
        ...

    def route(self, origin: str, destination: str, mode: str) -> RouteDetails:
        ...


class NullMapsProvider:
    def eta(self, origin: str, destination: str, mode: str, depart_at: datetime) -> RouteEstimate:
        raise NotImplementedError("Maps provider is not configured")

    def route(self, origin: str, destination: str, mode: str) -> RouteDetails:
        raise NotImplementedError("Maps provider is not configured")


class GoogleMapsProvider:
    def __init__(self, api_key: str):
        self._api_key = api_key

    def eta(self, origin: str, destination: str, mode: str, depart_at: datetime) -> RouteEstimate:
        url = "https://maps.googleapis.com/maps/api/directions/json"
        params = {
            "origin": origin,
            "destination": destination,
            "mode": mode,
            "departure_time": int(depart_at.timestamp()),
            "key": self._api_key,
        }
        response = httpx.get(url, params=params, timeout=10)
        response.raise_for_status()
        data = response.json()
        route = data.get("routes", [{}])[0]
        leg = route.get("legs", [{}])[0]
        duration = leg.get("duration_in_traffic") or leg.get("duration") or {}
        return RouteEstimate(
            duration_minutes=max(1, int(duration.get("value", 0) / 60)),
            distance_km=leg.get("distance", {}).get("value", 0) / 1000 if leg.get("distance") else None,
            summary=route.get("summary"),
        )

    def route(self, origin: str, destination: str, mode: str) -> RouteDetails:
        url = "https://maps.googleapis.com/maps/api/directions/json"
        params = {
            "origin": origin,
            "destination": destination,
            "mode": mode,
            "key": self._api_key,
        }
        response = httpx.get(url, params=params, timeout=10)
        response.raise_for_status()
        data = response.json()
        route = data.get("routes", [{}])[0]
        leg = route.get("legs", [{}])[0]
        duration = leg.get("duration") or {}
        steps = [step.get("html_instructions", "") for step in leg.get("steps", [])]
        return RouteDetails(
            duration_minutes=max(1, int(duration.get("value", 0) / 60)),
            distance_km=leg.get("distance", {}).get("value", 0) / 1000 if leg.get("distance") else None,
            summary=route.get("summary"),
            steps=[urllib.parse.unquote_plus(step) for step in steps if step],
        )


class MapboxProvider:
    def __init__(self, access_token: str):
        self._access_token = access_token

    def eta(self, origin: str, destination: str, mode: str, depart_at: datetime) -> RouteEstimate:
        coordinates = f"{origin};{destination}"
        url = f"https://api.mapbox.com/directions/v5/mapbox/{mode}/{coordinates}"
        params = {"access_token": self._access_token}
        response = httpx.get(url, params=params, timeout=10)
        response.raise_for_status()
        data = response.json()
        route = data.get("routes", [{}])[0]
        return RouteEstimate(
            duration_minutes=max(1, int(route.get("duration", 0) / 60)),
            distance_km=route.get("distance", 0) / 1000 if route.get("distance") else None,
            summary=route.get("legs", [{}])[0].get("summary"),
        )

    def route(self, origin: str, destination: str, mode: str) -> RouteDetails:
        coordinates = f"{origin};{destination}"
        url = f"https://api.mapbox.com/directions/v5/mapbox/{mode}/{coordinates}"
        params = {"access_token": self._access_token, "steps": "true"}
        response = httpx.get(url, params=params, timeout=10)
        response.raise_for_status()
        data = response.json()
        route = data.get("routes", [{}])[0]
        steps = []
        for leg in route.get("legs", []):
            for step in leg.get("steps", []):
                if step.get("maneuver", {}).get("instruction"):
                    steps.append(step["maneuver"]["instruction"])
        return RouteDetails(
            duration_minutes=max(1, int(route.get("duration", 0) / 60)),
            distance_km=route.get("distance", 0) / 1000 if route.get("distance") else None,
            summary=route.get("legs", [{}])[0].get("summary"),
            steps=steps or None,
        )


def get_maps_provider(provider_name: str | None = None) -> MapsProvider:
    name = (provider_name or os.getenv("MAPS_PROVIDER", "null")).lower()
    if name == "google":
        api_key = os.getenv("GOOGLE_MAPS_API_KEY")
        if not api_key:
            raise ValueError("GOOGLE_MAPS_API_KEY is required for Google Maps provider")
        return GoogleMapsProvider(api_key)
    if name == "mapbox":
        token = os.getenv("MAPBOX_ACCESS_TOKEN")
        if not token:
            raise ValueError("MAPBOX_ACCESS_TOKEN is required for Mapbox provider")
        return MapboxProvider(token)
    if name == "null":
        return NullMapsProvider()
    raise ValueError(f"Unknown maps provider: {name}")
