"""Assign green, amber and red bands from config/thresholds.yaml.

The code holds no threshold values. Each module has its own section in
config/thresholds.yaml with three parts:

- ``bands``: one rule per indicator key. A rule lists ordered ``conditions``
  (band, direction lt|le|gt|ge, value); the first condition that matches decides
  the band, otherwise the ``otherwise`` band applies. Every rule states its
  ``rationale`` and a ``source`` or the word ASSUMPTION.
- ``watch``: early-warning rules (indicator, direction, value, rationale, source).
- ``parameters``: method settings (value, rationale, source).
"""

from __future__ import annotations

import math
from operator import ge, gt, le, lt
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from . import repo_root
from .schema import Band

ASSUMPTION = "ASSUMPTION"
COMPARISONS = {"lt": lt, "le": le, "gt": gt, "ge": ge}
WORDS = {"lt": "below", "le": "at or below", "gt": "above", "ge": "at or above"}
BAND_WORDS = {
    "green": "Within threshold",
    "amber": "Monitor",
    "red": "Review",
    "n/a": "Data unavailable",
}
Direction = Literal["lt", "le", "gt", "ge"]
Colour = Literal["green", "amber", "red"]


class ThresholdError(ValueError):
    """A threshold is missing or malformed."""


class Condition(BaseModel):
    """One ordered comparison inside a band rule."""

    model_config = ConfigDict(extra="forbid")

    band: Colour
    direction: Direction
    value: float
    rationale: str | None = None

    @model_validator(mode="after")
    def _finite(self) -> Condition:
        if not math.isfinite(self.value):
            raise ValueError("threshold value must be finite")
        return self


class BandRule(BaseModel):
    """A banding rule for one indicator."""

    model_config = ConfigDict(extra="forbid")

    conditions: list[Condition] = Field(min_length=1)
    otherwise: Colour
    rationale: str = Field(min_length=1)
    source: str = Field(min_length=1)
    label: str | None = None


class WatchRule(BaseModel):
    """An early-warning rule."""

    model_config = ConfigDict(extra="forbid")

    indicator: str | None = None
    direction: Direction
    value: float
    rationale: str = Field(min_length=1)
    source: str = Field(min_length=1)


class Parameter(BaseModel):
    """A method setting with its justification."""

    model_config = ConfigDict(extra="allow")

    value: Any
    rationale: str = Field(min_length=1)
    source: str = Field(min_length=1)


class ModuleThresholds(BaseModel):
    """The validated section of one module."""

    model_config = ConfigDict(extra="allow")

    bands: dict[str, BandRule] = Field(default_factory=dict)
    watch: dict[str, WatchRule] = Field(default_factory=dict)
    parameters: dict[str, Parameter] = Field(default_factory=dict)


def _read(path: Path | str | None) -> dict[str, Any]:
    file = Path(path) if path else repo_root() / "config" / "thresholds.yaml"
    data = yaml.safe_load(file.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ThresholdError(f"{file}: top level must be a mapping of module sections")
    return data


def load_thresholds(path: Path | str | None, module: str) -> dict[str, Any]:
    """Validate a module's section and return it as plain data (bands, watch, parameters, ...)."""
    data = _read(path)
    if module not in data:
        raise ThresholdError(f"config/thresholds.yaml has no section for module {module!r}")
    try:
        ModuleThresholds.model_validate(data[module])
    except ValidationError as exc:
        raise ThresholdError(f"thresholds for {module!r} are invalid: {exc}") from exc
    return data[module]


def matching_condition(value: float, rule: dict[str, Any]) -> dict[str, Any] | None:
    """Return the first configured condition that the value satisfies."""
    for condition in rule["conditions"]:
        if COMPARISONS[condition["direction"]](value, condition["value"]):
            return condition
    return None


def assign_band(value: float | None, rule: dict[str, Any] | None) -> Band:
    """Return the first matching band, or n/a for a missing value or an unbanded indicator."""
    if value is None or not rule:
        return "n/a"
    if not math.isfinite(value):
        raise ThresholdError("value must be finite")
    matched = matching_condition(value, rule)
    return matched["band"] if matched else rule["otherwise"]


def _number(value: float) -> str:
    """Readable number: thousands separators when large, three significant digits otherwise."""
    if abs(value) >= 1000:
        return f"{value:,.0f}"
    text = f"{value:.3g}"
    if "e" in text:
        text = f"{value:.6f}".rstrip("0").rstrip(".")
    return text


def describe_band(value: float, band: Band, rule: dict[str, Any]) -> str:
    """Explain the band in one plain-English sentence, with the basis of the threshold."""
    basis = "project assumption" if rule["source"] == ASSUMPTION else "cited source"
    matched = matching_condition(value, rule)
    if matched:
        why = f"{_number(value)} is {WORDS[matched['direction']]} {_number(matched['value'])}"
    else:
        why = f"{_number(value)} {_outside(value, rule['conditions'])}"
    return f"{BAND_WORDS[band]}: {why} (threshold basis: {basis})."


def _outside(value: float, conditions: list[dict[str, Any]]) -> str:
    """Say where a value that met no condition lies relative to the cutoffs."""
    lows = [c["value"] for c in conditions if c["direction"] in ("ge", "gt")]
    highs = [c["value"] for c in conditions if c["direction"] in ("le", "lt")]
    if lows and not highs and value < min(lows):
        return f"is below {_number(min(lows))}"
    if highs and not lows and value > max(highs):
        return f"is above {_number(max(highs))}"
    return "lies between the configured cutoffs"


class Thresholds:
    """Convenience wrapper around one module's section."""

    def __init__(self, module: str, data: dict[str, Any]) -> None:
        self.module = module
        self.data = data

    @classmethod
    def load(cls, module: str, path: Path | str | None = None) -> Thresholds:
        """Load and validate the section of one module."""
        return cls(module, load_thresholds(path, module))

    @property
    def rules(self) -> dict[str, Any]:
        """Band rules keyed by indicator."""
        return self.data.get("bands", {})

    def rule(self, key: str) -> dict[str, Any]:
        """Return the rule for an indicator key or raise ThresholdError."""
        try:
            return self.rules[key]
        except KeyError:
            raise ThresholdError(f"no threshold for {key!r} in module {self.module!r}") from None

    def band(self, key: str, value: float | bool | None) -> tuple[Band, str]:
        """Return the band of a value and the sentence that explains it."""
        rule = self.rule(key)
        if value is None:
            return "n/a", "No usable value for this period, so no band applies."
        number = float(value)
        band = assign_band(number, rule)
        return band, describe_band(number, band, rule)

    def parameter(self, name: str) -> Any:
        """Return the value of a method parameter."""
        try:
            return self.data["parameters"][name]["value"]
        except KeyError:
            raise ThresholdError(f"no parameter {name!r} in module {self.module!r}") from None
