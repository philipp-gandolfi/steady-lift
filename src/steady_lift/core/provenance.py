"""Provenance: every number Steady Lift shows carries at least one Source."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field, field_validator


def utc_now() -> str:
    """Return the current time as ISO 8601 UTC with a trailing Z, to the second."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def check_utc_timestamp(value: str) -> str:
    """Return an ISO 8601 timestamp unchanged if its offset is UTC.

    Raises ValueError for text that is not ISO 8601, for timestamps without a
    time zone and for offsets other than UTC.
    """
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"not an ISO 8601 timestamp: {value!r}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise ValueError(f"timestamp must be in UTC: {value!r}")
    return value


class Source(BaseModel):
    """Where a value came from."""

    model_config = ConfigDict(extra="forbid")

    dataset: str = Field(min_length=1, description='e.g. "SEC EDGAR XBRL companyfacts"')
    url: str = Field(min_length=1)
    retrieved_at: str = Field(description="ISO 8601 UTC")
    note: str = Field(default="", description="accession no., fiscal period, field name")

    @field_validator("retrieved_at")
    @classmethod
    def _retrieved_at_is_utc(cls, value: str) -> str:
        return check_utc_timestamp(value)
