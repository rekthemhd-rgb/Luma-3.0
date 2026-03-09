from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timezone, date, time, timedelta

import httpx


@dataclass
class WeatherSummary:
    temperature_c: float | None
    condition: str | None
    wind_speed_kmh: float | None
    precipitation_mm: float | None
    source: str
    observed_at: datetime | None


DEFAULT_BASE_URL = "https://api.brightsky.dev"


def get_current_weather(lat: float, lon: float, *, timeout_s: float = 8.0) -> WeatherSummary | None:
    base_url = os.getenv("BRIGHTSKY_BASE_URL", DEFAULT_BASE_URL).rstrip("/")
    now = datetime.now(timezone.utc)

    current = _fetch_current_weather(base_url, lat, lon, timeout_s)
    if current:
        return current

    fallback = _fetch_daily_weather(base_url, lat, lon, now, timeout_s)
    return fallback


def get_weather_for_date(
    lat: float,
    lon: float,
    target_date: date,
    *,
    target_hour: int = 12,
    timeout_s: float = 8.0,
) -> WeatherSummary | None:
    base_url = os.getenv("BRIGHTSKY_BASE_URL", DEFAULT_BASE_URL).rstrip("/")
    return _fetch_daily_weather_for_date(base_url, lat, lon, target_date, target_hour, timeout_s)


def _fetch_current_weather(
    base_url: str,
    lat: float,
    lon: float,
    timeout_s: float,
) -> WeatherSummary | None:
    try:
        response = httpx.get(
            f"{base_url}/current_weather",
            params={"lat": lat, "lon": lon},
            timeout=timeout_s,
        )
    except httpx.RequestError:
        return None
    if response.status_code != 200:
        return None
    payload = response.json()
    weather = payload.get("weather")
    if not isinstance(weather, dict):
        return None
    return _parse_weather_payload(weather, source="DWD (Bright Sky)")


def _fetch_daily_weather(
    base_url: str,
    lat: float,
    lon: float,
    now: datetime,
    timeout_s: float,
) -> WeatherSummary | None:
    try:
        response = httpx.get(
            f"{base_url}/weather",
            params={"lat": lat, "lon": lon, "date": now.date().isoformat()},
            timeout=timeout_s,
        )
    except httpx.RequestError:
        return None
    if response.status_code != 200:
        return None
    payload = response.json()
    weather_entries = payload.get("weather")
    if not isinstance(weather_entries, list) or not weather_entries:
        return None

    closest = None
    closest_delta = None
    for entry in weather_entries:
        timestamp = entry.get("timestamp")
        if not timestamp:
            continue
        try:
            observed_at = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        except ValueError:
            continue
        delta = abs((observed_at - now).total_seconds())
        if closest_delta is None or delta < closest_delta:
            closest = entry
            closest_delta = delta
    if not closest:
        return None
    return _parse_weather_payload(closest, source="DWD (Bright Sky)")


def _fetch_daily_weather_for_date(
    base_url: str,
    lat: float,
    lon: float,
    target_date: date,
    target_hour: int,
    timeout_s: float,
) -> WeatherSummary | None:
    try:
        response = httpx.get(
            f"{base_url}/weather",
            params={"lat": lat, "lon": lon, "date": target_date.isoformat()},
            timeout=timeout_s,
        )
    except httpx.RequestError:
        return None
    if response.status_code != 200:
        return None
    payload = response.json()
    weather_entries = payload.get("weather")
    if not isinstance(weather_entries, list) or not weather_entries:
        return None

    target_dt = datetime.combine(target_date, time(hour=target_hour, minute=0, tzinfo=timezone.utc))
    closest = None
    closest_delta = None
    for entry in weather_entries:
        timestamp = entry.get("timestamp")
        if not timestamp:
            continue
        try:
            observed_at = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        except ValueError:
            continue
        delta = abs((observed_at - target_dt).total_seconds())
        if closest_delta is None or delta < closest_delta:
            closest = entry
            closest_delta = delta
    if not closest:
        return None
    return _parse_weather_payload(closest, source="DWD (Bright Sky)")


def _parse_weather_payload(payload: dict, *, source: str) -> WeatherSummary:
    temp = _safe_float(payload.get("temperature"))
    wind = _safe_float(payload.get("wind_speed"))
    precip = _safe_float(payload.get("precipitation"))
    condition = payload.get("condition") if isinstance(payload.get("condition"), str) else None
    observed_at = None
    timestamp = payload.get("timestamp")
    if isinstance(timestamp, str):
        try:
            observed_at = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        except ValueError:
            observed_at = None
    return WeatherSummary(
        temperature_c=temp,
        condition=condition,
        wind_speed_kmh=wind,
        precipitation_mm=precip,
        source=source,
        observed_at=observed_at,
    )


def _safe_float(value: object) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
