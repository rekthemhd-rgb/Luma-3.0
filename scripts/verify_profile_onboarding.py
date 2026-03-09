from __future__ import annotations

import json
import subprocess
from urllib.request import Request, urlopen


REPO = r"C:\Users\kutte\Projects\Jarvis"
API = "http://localhost:8000"
DEVICE_TOKEN = "profile-e2e-token"


def run(cmd: list[str]) -> str:
    result = subprocess.run(cmd, cwd=REPO, check=True, capture_output=True, text=True)
    return (result.stdout or "").strip()


def http_json(method: str, path: str, headers: dict[str, str], payload: dict | None = None) -> object:
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers = {**headers, "Content-Type": "application/json"}
    req = Request(f"{API}{path}", headers=headers, method=method, data=data)
    with urlopen(req, timeout=20) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8"))


def main() -> int:
    print("1) alembic upgrade head")
    run(["docker", "compose", "exec", "-T", "api", "alembic", "upgrade", "head"])

    print("2) seed single user + device token")
    seed_code = """
import hashlib
from libs.core.database import get_session
from libs.core import models

raw = "profile-e2e-token"
with get_session() as s:
    u = s.get(models.User, 1)
    if u is None:
        u = models.User(id=1, email="kutterolfjonas@gmail.com", hashed_password="x", role=models.UserRole.OWNER, is_active=True)
        s.add(u); s.flush()
    d = s.query(models.Device).filter(models.Device.name == "profile-e2e-device").first()
    if d is None:
        d = models.Device(user_id=1, name="profile-e2e-device", device_type="phone")
        s.add(d); s.flush()
    th = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    t = s.query(models.DeviceToken).filter(models.DeviceToken.token_hash == th).first()
    if t is None:
        t = models.DeviceToken(device_id=d.id, token_hash=th, scopes=["events:read", "voice:write"])
    t.scopes = ["events:read", "voice:write"]
    s.add(t)
print("seed_ok")
"""
    run(["docker", "compose", "exec", "-T", "api", "python", "-c", seed_code])
    headers = {"X-Device-Token": DEVICE_TOKEN}

    print("3) fetch onboarding questions")
    q = http_json("GET", "/profile/onboarding/questions", headers)
    if not isinstance(q, dict) or not q.get("questions"):
        raise RuntimeError("No onboarding questions")

    print("4) answer questions and read profile")
    http_json("POST", "/profile/onboarding/answer", headers, {"question_id": "decision_risk", "answer": "low risk"})
    http_json("POST", "/profile/onboarding/answer", headers, {"question_id": "productivity_peak", "answer": "morning"})
    profile = http_json("GET", "/profile", headers)
    if not isinstance(profile, dict) or not profile.get("summary_json"):
        raise RuntimeError("Profile summary missing")

    print("verify_profile_onboarding: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
