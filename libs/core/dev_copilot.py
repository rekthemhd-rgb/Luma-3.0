from __future__ import annotations

from dataclasses import dataclass
import os
import shlex
import subprocess
from typing import Iterable

try:
    import resource
except ImportError:  # pragma: no cover - non-POSIX environments
    resource = None

ALLOWED_COMMANDS = {
    "pytest",
    "ruff",
    "mypy",
    "npm test",
    "docker build",
}

READ_ONLY_COMMANDS = {
    "pytest",
    "ruff",
    "mypy",
    "npm test",
}


@dataclass
class CommandResult:
    command: str
    stdout: str
    stderr: str
    exit_code: int


def validate_command(command: str) -> str:
    normalized = " ".join(command.strip().split())
    if normalized.startswith("npm test") and not _npm_test_available():
        raise ValueError("npm test is not available")
    if normalized.startswith("docker build") and not _docker_build_enabled():
        raise ValueError("docker build not allowed")
    for allowed in ALLOWED_COMMANDS:
        if normalized == allowed or normalized.startswith(f"{allowed} "):
            return normalized
    raise ValueError("Command not allowlisted")


def run_command(command: str, timeout_seconds: int = 120) -> CommandResult:
    normalized = validate_command(command)
    args = shlex.split(normalized)
    process = subprocess.run(
        args,
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
        preexec_fn=_limit_resources(timeout_seconds),
    )
    return CommandResult(
        command=normalized,
        stdout=process.stdout,
        stderr=process.stderr,
        exit_code=process.returncode,
    )


def allowlist() -> Iterable[str]:
    return sorted(ALLOWED_COMMANDS)


def requires_approval(command: str) -> bool:
    normalized = validate_command(command)
    allow_readonly = os.getenv("JARVIS_DEV_RUN_READONLY_NO_APPROVAL", "false").lower() in {"1", "true", "yes"}
    if allow_readonly and _is_read_only(normalized):
        return False
    return True


def _is_read_only(command: str) -> bool:
    return any(command == item or command.startswith(f"{item} ") for item in READ_ONLY_COMMANDS)


def _npm_test_available() -> bool:
    return os.path.exists("package.json")


def _docker_build_enabled() -> bool:
    return os.getenv("JARVIS_DEV_ALLOW_DOCKER_BUILD", "false").lower() in {"1", "true", "yes"}


def _limit_resources(timeout_seconds: int):
    if resource is None:
        return None

    cpu_limit = int(os.getenv("JARVIS_DEV_RUN_CPU_SECONDS", str(timeout_seconds)))
    memory_mb = int(os.getenv("JARVIS_DEV_RUN_MEMORY_MB", "512"))
    memory_bytes = memory_mb * 1024 * 1024
    process_limit = int(os.getenv("JARVIS_DEV_RUN_PROCESS_LIMIT", "64"))

    def _apply_limits() -> None:
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_limit, cpu_limit))
        resource.setrlimit(resource.RLIMIT_AS, (memory_bytes, memory_bytes))
        if hasattr(resource, "RLIMIT_NPROC"):
            resource.setrlimit(resource.RLIMIT_NPROC, (process_limit, process_limit))

    return _apply_limits

