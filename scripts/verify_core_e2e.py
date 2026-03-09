import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run(cmd: list[str]) -> int:
    print("$", " ".join(cmd))
    return subprocess.call(cmd, cwd=str(ROOT))


def main() -> int:
    os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")
    targets = [
        "apps/api/tests/test_jarvis_core_e2e.py",
        "apps/api/tests/test_intent_action_mapping_engine.py",
        "apps/api/tests/test_profile_onboarding.py",
    ]
    cmd = [sys.executable, "-m", "pytest", *targets]
    code = run(cmd)
    if code != 0:
        print("verify_core_e2e: FAIL")
        return code
    if os.getenv("VERIFY_LIVE_CONNECTORS", "").strip().lower() in {"1", "true", "yes", "on"}:
        live_cmd = [sys.executable, "scripts/verify_live_connectors.py"]
        live_code = run(live_cmd)
        if live_code != 0:
            if os.getenv("VERIFY_LIVE_CONNECTORS_SOFT_FAIL", "").strip().lower() in {"1", "true", "yes", "on"}:
                print(f"verify_core_e2e: WARN (live connectors failed with code {live_code}, soft-fail enabled)")
            else:
                print("verify_core_e2e: FAIL (live connectors)")
                return live_code
    print("verify_core_e2e: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
