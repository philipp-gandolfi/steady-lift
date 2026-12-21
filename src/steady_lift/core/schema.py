"""Shared models for all modules (Engineering Standard, section 4).

Modules may add their own models but must reuse these.
"""

from __future__ import annotations

import math
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .provenance import Source, check_utc_timestamp

__all__ = [
    "SCHEMA_VERSION",
    "Band",
    "EntityRef",
    "Filer",
    "FilerType",
    "Finding",
    "Indicator",
    "Source",
    "Unit",
    "coverage_of",
]

SCHEMA_VERSION = "1.0"

Band = Literal["green", "amber", "red", "n/a"]
Unit = Literal["ratio", "pct", "usd", "days", "hours", "quarters", "count", "text"]
FilerType = Literal["sec_10k", "sec_20f", "non_sec", "private", "unknown"]
Filer = FilerType

_FLAG = re.compile(r"^[a-z0-9]+(?:_[a-z0-9]+)*$")


class Indicator(BaseModel):
    """One observed value with its band, the reason for the band and its sources."""

    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, description='e.g. "liquidity.current_ratio"')
    label: str = Field(min_length=1)
    value: float | None
    unit: Unit
    period: str | None = Field(description='e.g. "FY2025", "TTM 2026-Q3"')
    band: Band
    rationale: str = Field(min_length=1, description="one plain-English sentence: why this band")
    sources: list[Source] = Field(min_length=1)

    @field_validator("value")
    @classmethod
    def _value_is_finite(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("value must be a finite number or None")
        return value

    @model_validator(mode="after")
    def _missing_value_has_no_band(self) -> Indicator:
        if self.value is None and self.unit != "text" and self.band != "n/a":
            raise ValueError(f"{self.key}: an indicator without a value must have band 'n/a'")
        return self


class EntityRef(BaseModel):
    """The company or organization a finding describes."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    cik: str | None = Field(default=None, pattern=r"^\d{10}$", description="10 digits, zero-padded")
    uei: str | None = Field(default=None, pattern=r"^[A-Z0-9]{12}$")
    country: str | None = Field(
        default=None, pattern=r"^[A-Z]{2}$", description="ISO 3166-1 alpha-2"
    )
    parent: str | None = None
    filer_type: FilerType = "unknown"


class Finding(BaseModel):
    """All indicators and flags for one entity in one run."""

    model_config = ConfigDict(extra="forbid")

    entity: EntityRef
    indicators: list[Indicator]
    flags: list[str] = Field(description='short machine-readable flags, e.g. "distress_zone"')
    coverage: float = Field(ge=0.0, le=1.0, description="share of indicators with a value")
    generated_at: str
    schema_version: str = SCHEMA_VERSION

    @field_validator("flags")
    @classmethod
    def _flags_are_machine_readable(cls, flags: list[str]) -> list[str]:
        for flag in flags:
            if not _FLAG.match(flag):
                raise ValueError(f"flag must be lower_snake_case: {flag!r}")
        return flags

    @field_validator("generated_at")
    @classmethod
    def _generated_at_is_utc(cls, value: str) -> str:
        return check_utc_timestamp(value)


def coverage_of(indicators: list[Indicator]) -> float:
    """Return the share of indicators that carry a usable value, rounded to four places.

    A text indicator counts as covered when its band is not 'n/a'.
    """
    if not indicators:
        return 0.0
    covered = sum(
        1
        for item in indicators
        if item.value is not None or (item.unit == "text" and item.band != "n/a")
    )
    return round(covered / len(indicators), 4)
