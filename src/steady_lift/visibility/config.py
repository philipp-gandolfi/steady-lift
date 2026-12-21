"""Settings of the Visibility Bridge from config/visibility.yaml and config/thresholds.yaml."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from steady_lift.core.bands import Thresholds

from .model import MODES, TIME_TYPES

WEIGHTS = ("completeness", "timeliness", "consistency", "validity")


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_field_length: int = Field(ge=20, le=10_000)
    max_input_bytes: int = Field(ge=1)


class Generic(BaseModel):
    model_config = ConfigDict(extra="forbid")
    synonyms: dict[str, str]
    modes: dict[str, str]
    time_types: dict[str, str]


class TmsExport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    columns: dict[str, str]
    milestones: dict[str, str]


class Dcsa(BaseModel):
    model_config = ConfigDict(extra="forbid")
    codes: dict[str, str]
    classifiers: dict[str, str]
    milestones: list[str]


class EventModel(BaseModel):
    """Event types, expected milestones per mode and the input mappings."""

    model_config = ConfigDict(extra="forbid")
    event_types: list[str]
    milestones: dict[str, list[str]]
    references: dict[str, list[str]]
    location_optional: list[str]
    trend_days: int = Field(ge=0, le=30)
    exceptions_shown: int = Field(ge=1, le=10_000)
    limits: Limits
    generic: Generic
    tms_export: TmsExport
    dcsa: Dcsa

    @model_validator(mode="after")
    def _consistent(self) -> EventModel:
        known = set(self.event_types)
        if set(self.milestones) != set(MODES) or set(self.references) != set(MODES):
            raise ValueError("milestones and references need exactly the modes sea and air")
        sequences = {**self.milestones, "dcsa": self.dcsa.milestones}
        for name, sequence in sequences.items():
            if len(set(sequence)) != len(sequence) or not set(sequence) <= known:
                raise ValueError(f"milestones for {name} must be distinct known event types")
        if not set(self.location_optional) <= known:
            raise ValueError("location_optional must list known event types")
        allowed = {"container_no", "bl_no", "awb_no"}
        if any(not set(refs) <= allowed for refs in self.references.values()):
            raise ValueError("references may list container_no, bl_no and awb_no")
        mapped = [
            *self.generic.synonyms.values(),
            *self.tms_export.milestones.values(),
            *self.dcsa.codes.values(),
        ]
        if not set(mapped) <= known:
            raise ValueError("every mapping must point to a known event type")
        times = [*self.generic.time_types.values(), *self.dcsa.classifiers.values()]
        if not set(times) <= set(TIME_TYPES) or not set(self.generic.modes.values()) <= set(MODES):
            raise ValueError("time types and modes must use the model's values")
        return self

    def sequence(self, mode: str, fmt: str) -> list[str]:
        """Expected milestones for a shipment of this mode read from this input format."""
        return self.dcsa.milestones if fmt == "dcsa" else self.milestones[mode]


class Settings(BaseModel):
    """Everything a run needs, validated once."""

    model: EventModel
    gone_dark_hours: float
    on_time_hours: float
    eta_grace_hours: float
    weights: dict[str, float]
    thresholds: Any  # core Thresholds for the readiness band

    @model_validator(mode="after")
    def _weights(self) -> Settings:
        if set(self.weights) != set(WEIGHTS) or any(w <= 0 for w in self.weights.values()):
            raise ValueError("the four readiness weights must be positive")
        if not math.isclose(sum(self.weights.values()), 1.0):
            raise ValueError("the readiness weights must add up to 1")
        if min(self.gone_dark_hours, self.on_time_hours, self.eta_grace_hours) <= 0:
            raise ValueError("hour thresholds must be positive")
        return self

    def threshold_record(self) -> dict[str, Any]:
        """The thresholds section as recorded in quality.json."""
        return self.thresholds.data


def load_settings(root: Path) -> Settings:
    """Read config/visibility.yaml and the visibility section of config/thresholds.yaml."""
    raw = yaml.safe_load((root / "config" / "visibility.yaml").read_text(encoding="utf-8"))
    model = EventModel.model_validate(raw)
    thresholds = Thresholds.load("visibility", root / "config" / "thresholds.yaml")
    thresholds.rule("readiness")
    return Settings(
        model=model,
        gone_dark_hours=float(thresholds.parameter("gone_dark_hours")),
        on_time_hours=float(thresholds.parameter("on_time_hours")),
        eta_grace_hours=float(thresholds.parameter("eta_grace_hours")),
        weights={name: float(thresholds.parameter(f"weight_{name}")) for name in WEIGHTS},
        thresholds=thresholds,
    )
