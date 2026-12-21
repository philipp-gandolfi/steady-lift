"""The command line follows the engineering standard exactly."""

from __future__ import annotations

import argparse
import sys
import types
from pathlib import Path

import pytest

from steady_lift.cli import build_parser, main


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert "steady-lift 0.1.0" in capsys.readouterr().out


@pytest.mark.parametrize(
    "argv",
    [
        [
            "snapshot",
            "--universe",
            "data/universe/partners.csv",
            "--out",
            "site/snapshot",
            "--offline",
        ],
        [
            "dependency",
            "--agency-subtier",
            "97AS",
            "--fiscal-year",
            "2025",
            "--top",
            "50",
            "--out",
            "site/dependency",
            "--offline",
        ],
        [
            "visibility",
            "--input",
            "data/synthetic/synthetic_milestones.csv",
            "--out",
            "site/visibility",
            "--offline",
        ],
        ["visibility", "--generate", "200", "--seed", "42", "--out", "data/synthetic"],
        ["site", "--out", "site"],
    ],
)
def test_parser_accepts_the_standard_commands(argv: list[str]) -> None:
    assert build_parser().parse_args(argv).command == argv[0]


def test_visibility_needs_input_or_generate() -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(["visibility", "--out", "site/visibility"])


def test_module_without_run_exits_with_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setitem(
        sys.modules, "steady_lift.snapshot", types.ModuleType("steady_lift.snapshot")
    )
    assert main(["snapshot", "--offline"]) == 2
    assert "not part of this build yet" in capsys.readouterr().err


def test_module_run_receives_the_arguments(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[argparse.Namespace] = []
    fake = types.ModuleType("steady_lift.dependency")
    fake.run = lambda args: seen.append(args) or 0  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "steady_lift.dependency", fake)
    assert main(["dependency", "--fiscal-year", "2026", "--offline"]) == 0
    assert seen[0].agency_subtier == "97AS"
    assert seen[0].fiscal_year == 2026
    assert seen[0].offline is True


def test_site_command_builds_the_index(tmp_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STEADY_LIFT_HOME", str(tmp_root))
    assert main(["site", "--out", str(tmp_root / "site")]) == 0
    assert (tmp_root / "site" / "index.html").is_file()


def test_site_command_refuses_a_live_run_without_include_live(
    tmp_root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("STEADY_LIFT_HOME", str(tmp_root))
    module = tmp_root / "site" / "dependency"
    module.mkdir(parents=True)
    (module / "index.html").write_text("<!doctype html>")
    (module / "findings.json").write_text('{"mode": "live", "findings": []}')
    assert main(["site", "--out", str(tmp_root / "site")]) == 2
    assert "synthetic offline demos only" in capsys.readouterr().err
    assert main(["site", "--out", str(tmp_root / "site"), "--include-live"]) == 0
    assert "Private review bundle" in (tmp_root / "site" / "index.html").read_text()
