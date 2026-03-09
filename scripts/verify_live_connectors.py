from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def _env_bool(name: str, default: bool = False) -> bool:
    value = str(os.getenv(name, "1" if default else "0")).strip().lower()
    return value in {"1", "true", "yes", "on"}


def _http_json(method: str, url: str, *, headers: dict[str, str] | None = None, payload: dict[str, Any] | None = None) -> Any:
    req_headers = dict(headers or {})
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    req = Request(url=url, method=method, headers=req_headers, data=data)
    with urlopen(req, timeout=20) as response:  # noqa: S310
        body = response.read().decode("utf-8")
    if not body.strip():
        return {}
    return json.loads(body)


@dataclass
class VerifyConfig:
    api_url: str
    require_google: bool
    require_pc_agent: bool
    dry_run: bool
    auto_register: bool


def _try_login(config: VerifyConfig, email: str, password: str) -> dict[str, str] | None:
    body = urlencode({"username": email, "password": password}).encode("utf-8")
    req = Request(
        url=f"{config.api_url}/auth/login",
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        data=body,
    )
    try:
        with urlopen(req, timeout=20) as response:  # noqa: S310
            token_payload = json.loads(response.read().decode("utf-8"))
    except HTTPError:
        return None
    token = str(token_payload.get("access_token") or "").strip()
    if not token:
        return None
    return {"Authorization": f"Bearer {token}"}


def _register_owner(config: VerifyConfig, email: str, password: str) -> None:
    payload = {"email": email, "password": password, "role": "OWNER"}
    try:
        _http_json("POST", f"{config.api_url}/auth/register", payload=payload)
    except HTTPError as exc:
        # 400/409 are fine when user already exists
        if exc.code not in {400, 409}:
            raise


def _login_headers(config: VerifyConfig) -> dict[str, str]:
    api_token = str(os.getenv("JARVIS_API_TOKEN", "")).strip()
    if api_token:
        return {"Authorization": f"Bearer {api_token}"}

    email = str(os.getenv("JARVIS_OWNER_EMAIL", "")).strip()
    password = str(os.getenv("JARVIS_OWNER_PASSWORD", "")).strip()
    if not email or not password:
        raise RuntimeError("Missing auth. Set JARVIS_API_TOKEN or JARVIS_OWNER_EMAIL/JARVIS_OWNER_PASSWORD.")
    headers = _try_login(config, email, password)
    if headers is not None:
        return headers
    if not config.auto_register:
        raise RuntimeError("Login failed and auto-register is disabled.")
    _register_owner(config, email, password)
    headers = _try_login(config, email, password)
    if headers is None:
        raise RuntimeError("Login failed after auto-register.")
    return headers


def main() -> int:
    config = VerifyConfig(
        api_url=str(os.getenv("API_URL", "http://localhost:8000")).rstrip("/"),
        require_google=_env_bool("VERIFY_REQUIRE_GOOGLE", default=False),
        require_pc_agent=_env_bool("VERIFY_REQUIRE_PC_AGENT", default=False),
        dry_run=_env_bool("VERIFY_DRY_RUN", default=False),
        auto_register=_env_bool("VERIFY_AUTO_REGISTER", default=True),
    )
    print(
        "verify_live_connectors config:",
        {
            "api_url": config.api_url,
            "require_google": config.require_google,
            "require_pc_agent": config.require_pc_agent,
            "dry_run": config.dry_run,
            "auto_register": config.auto_register,
        },
    )
    if config.dry_run:
        print("verify_live_connectors: DRY_RUN PASS")
        return 0

    try:
        headers = _login_headers(config)
        health = _http_json("GET", f"{config.api_url}/healthz")
        print("healthz:", health)

        connectors = _http_json("GET", f"{config.api_url}/connectors", headers=headers)
        connectors = connectors if isinstance(connectors, list) else []
        providers = {str(item.get('provider') or '').strip().lower() for item in connectors if isinstance(item, dict)}
        print("connectors:", sorted(providers))

        google_connected = "google" in providers
        if config.require_google and not google_connected:
            raise RuntimeError("Google connector required but not connected.")
        if google_connected:
            calendar_today = _http_json("GET", f"{config.api_url}/calendar/today", headers=headers)
            print("calendar/today_count:", len(calendar_today) if isinstance(calendar_today, list) else -1)
            email_probe = _http_json("GET", f"{config.api_url}/email/search?q=in%3Ainbox", headers=headers)
            messages = email_probe.get("messages") if isinstance(email_probe, dict) else None
            print("email/search_count:", len(messages) if isinstance(messages, list) else -1)
        else:
            print("google connector missing -> calendar/email live checks skipped")

        pc_health = _http_json("GET", f"{config.api_url}/pc-control/health", headers=headers)
        print("pc_control/health:", pc_health)
        pc_reachable = bool((pc_health or {}).get("configured")) and bool((pc_health or {}).get("reachable"))
        if config.require_pc_agent and not pc_reachable:
            raise RuntimeError("PC agent required but not reachable/configured.")
        if pc_reachable:
            pc_state = _http_json("GET", f"{config.api_url}/pc-control/state", headers=headers)
            print("pc_control/state_keys:", sorted(pc_state.keys()) if isinstance(pc_state, dict) else [])
        else:
            print("pc agent unavailable -> state live check skipped")

        print("verify_live_connectors: PASS")
        return 0
    except HTTPError as exc:
        payload = exc.read().decode("utf-8") if exc.fp else ""
        print(f"verify_live_connectors: HTTP FAIL {exc.code} {exc.reason} {payload}")
        return 2
    except URLError as exc:
        print(f"verify_live_connectors: NETWORK FAIL {exc}")
        return 3
    except Exception as exc:  # noqa: BLE001
        print(f"verify_live_connectors: FAIL {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
