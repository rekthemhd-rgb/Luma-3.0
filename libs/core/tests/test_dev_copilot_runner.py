import os
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT_DIR))

from libs.core import dev_copilot


def test_requires_approval_defaults_to_true(monkeypatch):
    monkeypatch.delenv("JARVIS_DEV_RUN_READONLY_NO_APPROVAL", raising=False)
    assert dev_copilot.requires_approval("pytest -q") is True


def test_requires_approval_can_skip_for_readonly(monkeypatch):
    monkeypatch.setenv("JARVIS_DEV_RUN_READONLY_NO_APPROVAL", "true")
    assert dev_copilot.requires_approval("pytest -q") is False


def test_validate_rejects_npm_without_package(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError):
        dev_copilot.validate_command("npm test")


def test_validate_allows_npm_with_package(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    assert dev_copilot.validate_command("npm test") == "npm test"


def test_validate_docker_build_requires_flag(monkeypatch):
    monkeypatch.delenv("JARVIS_DEV_ALLOW_DOCKER_BUILD", raising=False)
    with pytest.raises(ValueError):
        dev_copilot.validate_command("docker build .")
    monkeypatch.setenv("JARVIS_DEV_ALLOW_DOCKER_BUILD", "true")
    assert dev_copilot.validate_command("docker build .") == "docker build ."

