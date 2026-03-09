from __future__ import annotations

import argparse
import json
import os
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def _post_form_json(url: str, form_data: dict[str, str]) -> dict:
    data = urlencode(form_data).encode("utf-8")
    req = Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    with urlopen(req, timeout=20) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8"))


def _get_json(url: str, headers: dict[str, str]) -> dict:
    req = Request(url, method="GET")
    for key, value in headers.items():
        req.add_header(key, value)
    with urlopen(req, timeout=20) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description="Review adaptive policy tuning recommendation from /diagnostics.")
    parser.add_argument("--api-base", default=os.getenv("API_BASE_URL", "http://localhost:8000"))
    parser.add_argument("--email", default=os.getenv("ADAPTIVE_REVIEW_EMAIL", "owner@example.com"))
    parser.add_argument("--password", default=os.getenv("ADAPTIVE_REVIEW_PASSWORD", "owner"))
    parser.add_argument("--json", action="store_true", help="Print recommendation as compact JSON only.")
    args = parser.parse_args()

    login_payload = _post_form_json(
        f"{args.api_base.rstrip('/')}/auth/login",
        {"username": args.email, "password": args.password},
    )
    token = str(login_payload.get("access_token") or "").strip()
    if not token:
        raise RuntimeError("Login failed: no access_token in response")

    diagnostics = _get_json(
        f"{args.api_base.rstrip('/')}/diagnostics",
        {"Authorization": f"Bearer {token}"},
    )
    readiness = diagnostics.get("autonomy_operational_readiness") or diagnostics.get("readiness") or {}
    kpis = readiness.get("kpis") or {}
    tuning = readiness.get("adaptive_tuning") or {}

    output = {
        "generated_at": diagnostics.get("generated_at"),
        "target_profile": tuning.get("target_profile"),
        "confidence": tuning.get("confidence"),
        "reason": tuning.get("reason"),
        "kpis": {
            "usage_events": kpis.get("usage_events"),
            "unnecessary_question_rate": kpis.get("unnecessary_question_rate"),
            "adaptive_forced_ask_24h": kpis.get("implicit_policy_adaptive_forced_ask_24h"),
            "uncertain_forced_ask_24h": kpis.get("implicit_policy_uncertain_forced_ask_24h"),
            "clarification_bias_active": kpis.get("clarification_bias_active"),
        },
        "recommended_env": tuning.get("recommended_env") or {},
    }

    if args.json:
        print(json.dumps(output, ensure_ascii=True, separators=(",", ":")))
        return 0

    print("Adaptive policy review")
    print(f"- generated_at: {output['generated_at']}")
    print(f"- target_profile: {output['target_profile']}")
    print(f"- confidence: {output['confidence']}")
    print(f"- reason: {output['reason']}")
    print("- kpis:")
    print(f"  usage_events={output['kpis']['usage_events']}")
    print(f"  unnecessary_question_rate={output['kpis']['unnecessary_question_rate']}")
    print(f"  adaptive_forced_ask_24h={output['kpis']['adaptive_forced_ask_24h']}")
    print(f"  uncertain_forced_ask_24h={output['kpis']['uncertain_forced_ask_24h']}")
    print(f"  clarification_bias_active={output['kpis']['clarification_bias_active']}")

    recommended_env = output["recommended_env"]
    if recommended_env:
        print("\nSuggested .env override:")
        for key in ("JARVIS_ADAPTIVE_POLICY_ENABLED", "JARVIS_ADAPTIVE_POLICY_DELTA_THRESHOLD"):
            if key in recommended_env:
                print(f"{key}={recommended_env[key]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
