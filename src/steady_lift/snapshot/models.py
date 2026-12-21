"""Partner Snapshot types and shared source conventions."""

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from steady_lift.core.provenance import Source
from steady_lift.core.render import DISCLAIMER
from steady_lift.core.schema import Band, Filer, Finding, Indicator

Mode = Literal["air", "sea", "multimodal"]


class Partner(BaseModel):
    """A legal operator named in the portfolio universe."""

    name: str
    mode: Mode
    filer_type: Filer
    cik: str | None = Field(None, pattern=r"^[0-9]{10}$")
    parent: str | None = None
    parent_cik: str | None = Field(None, pattern=r"^[0-9]{10}$")
    country: str = Field(pattern=r"^[A-Z]{2}$")
    programs: str = ""
    source_url: str
    notes: str = ""
    verified_on: date | None = None

    @property
    def is_filer(self) -> bool:
        """Indicate that company-level SEC data may be attributed to this operator."""
        return self.filer_type in ("sec_10k", "sec_20f")


class Identity(BaseModel):
    """Sourced optional identifiers beyond the standard universe CSV."""

    name: str
    uei: str | None = Field(None, pattern=r"^[0-9A-Z]{12}$")
    uei_source_url: str | None = None
    parent_country: str | None = Field(None, pattern=r"^[A-Z]{2}$")
    parent_source_url: str | None = None
    verified_on: date | None = None


class Capacity(BaseModel):
    """One periodic, whole-company commercial operating observation."""

    name: str
    metric: Literal["aircraft", "vessels", "cargo_feu"]
    as_of: str
    value: int = Field(ge=0)
    source_url: str
    note: str
    verified_on: date | None = None


class Event(BaseModel):
    """A distinct public filing accession and its relevant item labels."""

    accession: str
    filed: str
    form: str
    items: list[str]
    source: Source


class Change(BaseModel):
    """A comparable indicator or watch change since the prior report."""

    label: str
    before: str
    after: str
    sources: list[Source] = Field(default_factory=list)
    # Exact observations for HTML formatting; machine exports retain before/after.
    before_indicator: Indicator | None = Field(default=None, exclude=True)
    after_indicator: Indicator | None = Field(default=None, exclude=True)


class Snapshot(Finding):
    """Partner report and output-ready supporting observations."""

    slug: str
    mode: Mode
    programs: str
    parent_cik: str | None = None
    parent_country: str | None = None
    identity_sources: list[Source]
    history: list[Indicator]
    events: list[Event]
    section_bands: dict[str, Band]
    changes: list[Change]
    comparison_status: str
    coverage_sources: list[Source]


class Portfolio(BaseModel):
    """Versioned exchange format and previous-run state."""

    schema_version: Literal["1.0"] = "1.0"
    disclaimer: str = DISCLAIMER
    generated_at: str
    mode: Literal["offline", "live"]
    data_window: str
    findings: list[Snapshot]


@dataclass(frozen=True)
class Observed:
    """A provider value and the records needed to explain it."""

    value: float
    sources: tuple[Source, ...]


def verified_stamp(day: date | None, record: str) -> str:
    """Timestamp of a hand-checked public record: the day someone verified it at its source."""
    if day is None:
        raise ValueError(f"{record} needs a verified_on date (YYYY-MM-DD) in its CSV row")
    return f"{day.isoformat()}T00:00:00Z"


def fixture_source(path: Path, as_of: str, note: str = "") -> Source:
    """Identify a synthetic source using a stable relative URI."""
    return Source(dataset="Synthetic fixture", url=path.as_posix(), retrieved_at=as_of, note=note)
