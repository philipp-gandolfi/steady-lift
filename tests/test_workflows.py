"""The public site carries synthetic demos only; live results stay in a private repository."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
MODULE_COMMANDS = ("steady-lift snapshot", "steady-lift dependency", "steady-lift visibility")
PAGES_ACTIONS = ("configure-pages", "upload-pages-artifact", "deploy-pages")


def workflow(name: str) -> tuple[dict[str, Any], str]:
    text = (WORKFLOWS / name).read_text(encoding="utf-8")
    return yaml.safe_load(text), text


def commands(job: dict[str, Any]) -> list[str]:
    return [line.strip() for step in job["steps"] for line in step.get("run", "").splitlines()]


def test_demo_site_builds_every_module_offline() -> None:
    data, text = workflow("pages.yml")
    build = data["jobs"]["build"]
    assert build["if"] == "${{ !github.event.repository.private }}"
    lines = commands(build)
    for command in MODULE_COMMANDS:
        calls = [line for line in lines if line.startswith(command)]
        assert calls, command
        assert all("--offline" in line for line in calls), calls
    assert "steady-lift site --out site" in lines
    assert "--include-live" not in text
    assert "SL_USER_AGENT" not in text


def test_live_run_stays_private() -> None:
    data, text = workflow("live.yml")
    job = data["jobs"]["live"]
    first = job["steps"][0]
    assert first["name"] == "Refuse a public repository"
    assert '!= "private"' in first["run"]
    assert "exit 1" in first["run"]
    check = next(step for step in job["steps"] if step.get("name") == "Check configuration")
    assert "*@*" in check["run"]
    assert "steady-lift site --out site --include-live" in commands(job)
    for action in PAGES_ACTIONS:
        assert action not in text
    assert "pages: write" not in text
    upload = [step for step in job["steps"] if "upload-artifact" in step.get("uses", "")]
    assert len(upload) == 1
    assert upload[0]["with"]["retention-days"] == 90


def test_only_the_demo_site_deploys_to_pages() -> None:
    for path in WORKFLOWS.glob("*.yml"):
        text = path.read_text(encoding="utf-8")
        if any(action in text for action in PAGES_ACTIONS):
            assert path.name == "pages.yml", path.name
