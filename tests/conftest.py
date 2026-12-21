"""Test setup: no network access, fixed repository root."""

from __future__ import annotations

import shutil
import socket
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Block every socket connection and pin the repository root."""

    def refuse(*args: object, **kwargs: object) -> None:
        raise RuntimeError("network access is disabled in tests")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setenv("STEADY_LIFT_HOME", str(ROOT))


@pytest.fixture
def root() -> Path:
    """The real repository root."""
    return ROOT


@pytest.fixture
def tmp_root(tmp_path: Path) -> Path:
    """A throwaway repository root with the real config and templates."""
    shutil.copytree(ROOT / "config", tmp_path / "config")
    shutil.copytree(ROOT / "templates", tmp_path / "templates")
    return tmp_path


@pytest.fixture
def settings():
    """Source settings of the Dependency Check (config/sources.yaml, section dependency)."""
    from steady_lift.dependency.api import load_sources

    return load_sources(ROOT / "config" / "sources.yaml")


@pytest.fixture
def cutoffs():
    """Thresholds of the Dependency Check (config/thresholds.yaml, section dependency)."""
    from steady_lift.dependency.config import load_thresholds

    return load_thresholds(ROOT / "config" / "thresholds.yaml")
