"""Bands come only from the thresholds file, in ordered conditions per module."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from steady_lift.core.bands import (
    ThresholdError,
    Thresholds,
    assign_band,
    describe_band,
    load_thresholds,
)

FIXTURE = Path(__file__).parent / "fixtures" / "thresholds_test.yaml"


@pytest.fixture
def th() -> Thresholds:
    return Thresholds.load("testmod", FIXTURE)


@pytest.mark.parametrize(
    ("value", "band"),
    [(0.99, "red"), (1.0, "amber"), (1.49, "amber"), (1.5, "green"), (3, "green")],
)
def test_first_matching_condition_decides(th: Thresholds, value: float, band: str) -> None:
    assert th.band("current_ratio", value)[0] == band


@pytest.mark.parametrize(
    ("value", "band"), [(1.099, "red"), (1.10, "amber"), (2.60, "amber"), (2.601, "green")]
)
def test_open_and_closed_boundaries(th: Thresholds, value: float, band: str) -> None:
    assert assign_band(value, th.rule("altman_z")) == band


def test_rule_without_red_never_turns_red(th: Thresholds) -> None:
    assert th.band("cyber_filings", 0)[0] == "green"
    assert th.band("cyber_filings", 5)[0] == "amber"


def test_missing_value_gets_no_band(th: Thresholds) -> None:
    band, why = th.band("current_ratio", None)
    assert band == "n/a"
    assert "No usable value" in why
    assert assign_band(None, th.rule("current_ratio")) == "n/a"
    assert assign_band(1.0, None) == "n/a"


def test_sentence_is_neutral_and_names_its_basis(th: Thresholds) -> None:
    assert th.band("current_ratio", 0.421053)[1] == (
        "Review: 0.421 is below 1 (threshold basis: project assumption)."
    )
    assert th.band("altman_z", 1.5)[1] == (
        "Monitor: 1.5 lies between the configured cutoffs (threshold basis: cited source)."
    )
    assert describe_band(41_200_000, "green", th.rule("current_ratio")).startswith(
        "Within threshold: 41,200,000 is at or above 1.5"
    )


def test_unknown_key_and_parameter(th: Thresholds) -> None:
    with pytest.raises(ThresholdError):
        th.band("not.a.rule", 1.0)
    assert th.parameter("fuel_shock") == 0.2
    with pytest.raises(ThresholdError):
        th.parameter("missing")


def test_non_finite_value_raises(th: Thresholds) -> None:
    with pytest.raises(ThresholdError):
        th.band("current_ratio", float("nan"))


GOOD = {
    "conditions": [{"band": "red", "direction": "lt", "value": 1}],
    "otherwise": "green",
    "rationale": "r",
    "source": "s",
}


@pytest.mark.parametrize(
    "rule",
    [
        {**GOOD, "rationale": ""},
        {k: v for k, v in GOOD.items() if k != "source"},
        {**GOOD, "conditions": []},
        {**GOOD, "conditions": [{"band": "red", "direction": "sideways", "value": 1}]},
        {**GOOD, "conditions": [{"band": "purple", "direction": "lt", "value": 1}]},
        {**GOOD, "conditions": [{"band": "red", "direction": "lt", "value": float("inf")}]},
        {**GOOD, "otherwise": "n/a"},
        {**GOOD, "score": 3},
    ],
)
def test_invalid_rules_are_rejected(tmp_path: Path, rule: dict) -> None:
    file = tmp_path / "thresholds.yaml"
    file.write_text(yaml.safe_dump({"m": {"bands": {"k": rule}}}))
    with pytest.raises(ThresholdError):
        load_thresholds(file, "m")


def test_missing_module_and_bad_top_level(tmp_path: Path) -> None:
    with pytest.raises(ThresholdError):
        load_thresholds(FIXTURE, "absent")
    file = tmp_path / "thresholds.yaml"
    file.write_text("- 1\n- 2\n")
    with pytest.raises(ThresholdError):
        load_thresholds(file, "m")


def test_project_thresholds_load_for_every_module_section(root: Path) -> None:
    data = yaml.safe_load((root / "config" / "thresholds.yaml").read_text())
    for module in data:
        assert isinstance(Thresholds.load(module).rules, dict)
