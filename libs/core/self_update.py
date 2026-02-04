from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import os
import subprocess
from typing import Iterable

from . import backup_orchestrator, models


@dataclass
class CommandResult:
    command: str
    stdout: str
    stderr: str
    exit_code: int


class CommandRunner:
    def run(self, command: list[str]) -> CommandResult:
        process = subprocess.run(command, capture_output=True, text=True)
        return CommandResult(
            command=" ".join(command),
            stdout=process.stdout,
            stderr=process.stderr,
            exit_code=process.returncode,
        )


class SelfUpdateManager:
    def __init__(self, runner: CommandRunner | None = None):
        self.runner = runner or CommandRunner()

    def deploy(
        self,
        session,
        user_id: int,
        version: str,
        use_built_images_only: bool = False,
    ) -> tuple[models.Release, models.DeploymentAttempt]:
        release = models.Release(
            version=version,
            status=models.ReleaseStatus.PENDING,
            artifacts_json={},
            created_at=datetime.utcnow(),
        )
        session.add(release)
        session.flush()
        attempt = models.DeploymentAttempt(
            release_id=release.id,
            status=models.DeploymentStatus.RUNNING,
            logs_json=[],
            rollback_performed=False,
            created_at=datetime.utcnow(),
        )
        session.add(attempt)
        session.flush()

        try:
            self._verify_clean_git(attempt, use_built_images_only)
            self._run_tests(attempt)
            self._build_images(attempt, version)
            backup_orchestrator.run_backup(session, user_id)
            self._deploy_compose(attempt, version)
            self._post_deploy_checks(attempt)
            attempt.status = models.DeploymentStatus.SUCCESS
            release.status = models.ReleaseStatus.SUCCESS
        except RuntimeError as exc:
            attempt.status = models.DeploymentStatus.FAILED
            release.status = models.ReleaseStatus.FAILED
            attempt.logs_json.append({"step": "error", "message": str(exc)})
            rollback_ok = self._rollback(attempt)
            attempt.rollback_performed = rollback_ok
            if rollback_ok:
                release.status = models.ReleaseStatus.ROLLED_BACK
                attempt.status = models.DeploymentStatus.ROLLED_BACK
            self._alert_failure(attempt)
        session.add(attempt)
        session.add(release)
        session.flush()
        return release, attempt

    def rollback(
        self,
        session,
        release: models.Release,
    ) -> models.DeploymentAttempt:
        attempt = models.DeploymentAttempt(
            release_id=release.id,
            status=models.DeploymentStatus.RUNNING,
            logs_json=[],
            rollback_performed=False,
            created_at=datetime.utcnow(),
        )
        session.add(attempt)
        session.flush()
        rollback_ok = self._rollback(attempt)
        attempt.rollback_performed = rollback_ok
        attempt.status = models.DeploymentStatus.ROLLED_BACK if rollback_ok else models.DeploymentStatus.FAILED
        release.status = models.ReleaseStatus.ROLLED_BACK if rollback_ok else models.ReleaseStatus.FAILED
        session.add(attempt)
        session.add(release)
        session.flush()
        return attempt

    def _verify_clean_git(self, attempt: models.DeploymentAttempt, use_built_images_only: bool) -> None:
        if use_built_images_only:
            attempt.logs_json.append({"step": "git", "status": "skipped"})
            return
        result = self.runner.run(["git", "status", "--porcelain"])
        if result.exit_code != 0:
            raise RuntimeError("Failed to verify git status")
        if result.stdout.strip():
            raise RuntimeError("Working tree is not clean")
        attempt.logs_json.append({"step": "git", "status": "clean"})

    def _run_tests(self, attempt: models.DeploymentAttempt) -> None:
        command = os.getenv("SELF_UPDATE_TEST_COMMAND", "pytest")
        result = self.runner.run(command.split())
        attempt.logs_json.append(_log_result("tests", result))
        if result.exit_code != 0:
            raise RuntimeError("Tests failed")

    def _build_images(self, attempt: models.DeploymentAttempt, version: str) -> None:
        compose_cmd = _compose_command()
        result = self.runner.run(compose_cmd + ["build", "--pull"])
        attempt.logs_json.append(_log_result("build", result))
        if result.exit_code != 0:
            raise RuntimeError("Image build failed")
        attempt.logs_json.append({"step": "tag", "version": version})

    def _deploy_compose(self, attempt: models.DeploymentAttempt, version: str) -> None:
        compose_cmd = _compose_command()
        pull_result = self.runner.run(compose_cmd + ["pull"])
        attempt.logs_json.append(_log_result("pull", pull_result))
        up_result = self.runner.run(compose_cmd + ["up", "-d"])
        attempt.logs_json.append(_log_result("up", up_result))
        if up_result.exit_code != 0:
            raise RuntimeError("Deploy failed")
        attempt.logs_json.append({"step": "deploy", "version": version})

    def _post_deploy_checks(self, attempt: models.DeploymentAttempt) -> None:
        health_url = os.getenv("SELF_UPDATE_HEALTH_URL", "http://localhost:8000/healthz")
        ready_url = os.getenv("SELF_UPDATE_READY_URL", "http://localhost:8000/readyz")
        for label, url in (("healthz", health_url), ("readyz", ready_url)):
            result = self.runner.run(["curl", "-fsS", url])
            attempt.logs_json.append(_log_result(label, result))
            if result.exit_code != 0:
                raise RuntimeError(f"Healthcheck failed: {label}")

    def _rollback(self, attempt: models.DeploymentAttempt) -> bool:
        previous_tag = os.getenv("SELF_UPDATE_PREVIOUS_VERSION", "")
        compose_cmd = _compose_command()
        result = self.runner.run(compose_cmd + ["up", "-d"])
        attempt.logs_json.append(_log_result("rollback", result))
        if previous_tag:
            attempt.logs_json.append({"step": "rollback", "version": previous_tag})
        return result.exit_code == 0

    def _alert_failure(self, attempt: models.DeploymentAttempt) -> None:
        attempt.logs_json.append({"step": "alert", "message": "Deployment failed; rollback attempted"})


def _compose_command() -> list[str]:
    base = os.getenv("SELF_UPDATE_DOCKER_COMPOSE", "docker compose")
    return base.split()


def _log_result(step: str, result: CommandResult) -> dict:
    return {
        "step": step,
        "command": result.command,
        "exit_code": result.exit_code,
        "stdout": result.stdout,
        "stderr": result.stderr,
    }


def list_releases(session) -> Iterable[models.Release]:
    return session.query(models.Release).order_by(models.Release.created_at.desc()).all()


def create_release(version: str) -> models.Release:
    return models.Release(
        version=version,
        status=models.ReleaseStatus.PENDING,
        artifacts_json={},
        created_at=datetime.utcnow(),
    )
