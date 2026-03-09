from __future__ import annotations

import json
import subprocess
import sys
from urllib.request import Request, urlopen


REPO = r"C:\Users\kutte\Projects\Jarvis"
DEVICE_TOKEN = "attention-e2e-token"


def run(cmd: list[str]) -> str:
    result = subprocess.run(cmd, cwd=REPO, check=True, capture_output=True, text=True)
    if result.stdout:
        return result.stdout.strip()
    return ""


def http_get_json(url: str, headers: dict[str, str]) -> object:
    req = Request(url, headers=headers, method="GET")
    with urlopen(req, timeout=15) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8"))


def main() -> int:
    print("1) alembic upgrade head")
    run(["docker", "compose", "exec", "-T", "api", "alembic", "upgrade", "head"])

    print("2) seed deterministic snapshot + device token")
    seed_code = """
from datetime import datetime, timedelta
import hashlib
from libs.core.database import get_session
from libs.core import models

raw = "attention-e2e-token"
now = datetime.utcnow()
event_id = f"evt-e2e-{int(now.timestamp())}"
start = (now + timedelta(minutes=30)).replace(microsecond=0).isoformat() + "Z"
end = (now + timedelta(minutes=60)).replace(microsecond=0).isoformat() + "Z"

with get_session() as s:
    u = s.get(models.User, 1)
    if u is None:
        u = models.User(
            id=1,
            email="kutterolfjonas@gmail.com",
            hashed_password="x",
            role=models.UserRole.OWNER,
            is_active=True,
        )
        s.add(u)
        s.flush()
    s.add(
        models.WorldStateSnapshot(
            user_id=1,
            ts=now,
            next_events_json=[{"id": event_id, "title": "E2E Attention Event", "start": start, "end": end}],
            active_tasks_json=[],
            comms_summary_json={"unread_total": 0, "unread_important_emails": 0},
            derived_risks_json=[],
        )
    )
    d = s.query(models.Device).filter(models.Device.name == "attention-e2e-device").first()
    if d is None:
        d = models.Device(user_id=1, name="attention-e2e-device", device_type="cli")
        s.add(d)
        s.flush()
    th = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    t = s.query(models.DeviceToken).filter(models.DeviceToken.token_hash == th).first()
    if t is None:
        t = models.DeviceToken(device_id=d.id, token_hash=th, scopes=["voice:write", "events:read"])
    t.scopes = ["voice:write", "events:read"]
    s.add(t)

    for user in s.query(models.User).all():
        policy = s.query(models.NotificationPolicy).filter(models.NotificationPolicy.user_id == user.id).first()
        if policy is None:
            policy = models.NotificationPolicy(user_id=user.id)
        policy.enabled = True
        policy.minimum_priority_to_notify = 0
        policy.categories_enabled_json = {
            "calendar": True,
            "email": True,
            "trading": True,
            "files": True,
            "system": True,
            "health": True,
        }
        policy.per_channel_json = {"hud": True, "mobile_push": True, "voice_hint": True}
        policy.quiet_hours_json = {"start": "22:00", "end": "07:30", "timezone": "Europe/Berlin"}
        policy.max_notifications_per_hour = 4
        policy.max_notifications_per_day = 20
        s.add(policy)

print("seed_ok")
"""
    run(["docker", "compose", "exec", "-T", "worker", "python", "-c", seed_code])

    print("3) run worker.attention_proactive_tick once")
    task_id = run(["docker", "compose", "exec", "-T", "worker", "celery", "-A", "worker.celery_app", "call", "worker.attention_proactive_tick"])
    print(f"tick_task_id={task_id}")

    print("4) query /attention/queue")
    headers = {"X-Device-Token": DEVICE_TOKEN}
    queue = http_get_json("http://localhost:8000/attention/queue", headers)
    if not isinstance(queue, list):
        raise RuntimeError("Queue response is not a list")
    has_calendar = False
    for item in queue:
        payload = item.get("payload") if isinstance(item, dict) else {}
        if isinstance(payload, dict) and payload.get("category") == "calendar":
            has_calendar = True
            break
    if not has_calendar:
        raise RuntimeError("No calendar attention signal found in /attention/queue")
    print(f"queue_items={len(queue)} calendar_signal_found={has_calendar}")

    print("5) query /attention/policy")
    policy = http_get_json("http://localhost:8000/attention/policy", headers)
    if not isinstance(policy, dict):
        raise RuntimeError("Policy response is not an object")
    required = ["enabled", "quiet_hours", "max_notifications_per_hour", "max_notifications_per_day"]
    missing = [key for key in required if key not in policy]
    if missing:
        raise RuntimeError(f"Policy missing keys: {missing}")
    print("policy_defaults_ok=true")

    print("6) optional SSE check skipped (non-deterministic in CI timing)")
    print("verify_attention_e2e: PASS")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001
        print(f"verify_attention_e2e: FAIL: {exc}")
        raise
