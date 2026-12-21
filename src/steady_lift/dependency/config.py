"""Typed view of the dependency section in config/thresholds.yaml.

The shared file uses the common band format (ordered conditions per indicator)
and plain parameters. This module turns that section into the cutoffs the
matching, revenue and scoring steps use, so every value still lives in the
configuration file and nowhere in the code.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from steady_lift.core.bands import load_thresholds as load_module
from steady_lift.core.schema import Band

MODULE = "dependency"


class Cutoff(BaseModel):
    """Threshold, comparison direction and rationale."""

    value: float
    direction: Literal["at_least", "at_most"]
    rationale: str
    source: str
    band: Band | None = None

    def contains(self, observed: int | float | Decimal) -> bool:
        """Tell whether the observation meets the configured threshold."""
        target = Decimal(str(self.value))
        value = Decimal(str(observed))
        if self.direction == "at_least":
            return value >= target
        return value <= target


class Banding(BaseModel):
    """Band labels and ordered thresholds for the dependency module."""

    neutral: dict[str, Band]
    missing: dict[str, Band]
    dependency_review: Cutoff
    dependency_high: Cutoff
    cost_reimbursement_review: Cutoff

    def assign(self, value: int | float | Decimal | None, *cutoffs: Cutoff) -> Band:
        """Use the first matching cutoff or the neutral band."""
        if value is None:
            return self.missing["band"]
        for cutoff in cutoffs:
            if cutoff.contains(value) and cutoff.band is not None:
                return cutoff.band
        return self.neutral["band"]


class Thresholds(BaseModel):
    """Dependency configuration used by matching, revenue and scoring."""

    bands: Banding
    matching: dict[str, Cutoff]
    period: dict[str, Cutoff]


def _cutoff(rule: dict[str, Any], band: str) -> Cutoff:
    condition = next(c for c in rule["conditions"] if c["band"] == band)
    if condition["direction"] not in ("ge", "le"):
        raise ValueError(f"dependency cutoffs use ge or le, not {condition['direction']!r}")
    return Cutoff(
        value=condition["value"],
        direction="at_least" if condition["direction"] == "ge" else "at_most",
        rationale=condition.get("rationale") or rule["rationale"],
        source=rule["source"],
        band=band,
    )


def _parameter(spec: dict[str, Any]) -> Cutoff:
    return Cutoff(
        value=spec["value"],
        direction=spec["direction"],
        rationale=spec["rationale"],
        source=spec["source"],
    )


def load_thresholds(path: Path) -> Thresholds:
    """Read and validate the dependency section of config/thresholds.yaml."""
    data = load_module(path, MODULE)
    ratio = data["bands"]["dependency_ratio"]
    cost = data["bands"]["cost_reimbursement_share"]
    params = data["parameters"]
    return Thresholds(
        bands=Banding(
            neutral={"band": ratio["otherwise"]},
            missing={"band": "n/a"},
            dependency_review=_cutoff(ratio, "amber"),
            dependency_high=_cutoff(ratio, "red"),
            cost_reimbursement_review=_cutoff(cost, "amber"),
        ),
        matching={
            "minimum_score": _parameter(params["match_minimum_score"]),
            "minimum_margin": _parameter(params["match_minimum_margin"]),
            "weak_key_candidate": _parameter(params["match_weak_key_candidate"]),
        },
        period={
            name: _parameter(params[name])
            for name in ("minimum_annual_days", "maximum_annual_days", "minimum_overlap_days")
        },
    )
