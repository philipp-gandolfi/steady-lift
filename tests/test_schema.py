"""Shared models: the rules every module relies on."""

from __future__ import annotations

import math

import pytest
from pydantic import ValidationError

from steady_lift.core.schema import EntityRef, Finding, Indicator, Source, coverage_of

SRC = Source(
    dataset="SEC EDGAR XBRL companyfacts",
    url="https://data.sec.gov/api/xbrl/companyfacts/CIK0000000001.json",
    retrieved_at="2026-12-01T00:00:00Z",
    note="synthetic fixture",
)
ENTITY = EntityRef(
    name="Example Air Cargo Inc.", cik="0000000001", country="US", filer_type="sec_10k"
)


def make(**changes: object) -> Indicator:
    fields: dict[str, object] = {
        "key": "liquidity.current_ratio",
        "label": "Current ratio",
        "value": 0.94,
        "unit": "ratio",
        "period": "2026-Q3",
        "band": "red",
        "rationale": "Current ratio of 0.94 is below the review level of 1.00.",
        "sources": [SRC],
    }
    fields.update(changes)
    return Indicator(**fields)


def test_indicator_round_trips_through_json() -> None:
    ind = make()
    assert Indicator.model_validate_json(ind.model_dump_json()) == ind


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_non_finite_values_are_rejected(bad: float) -> None:
    with pytest.raises(ValidationError):
        make(value=bad)


def test_indicator_needs_at_least_one_source() -> None:
    with pytest.raises(ValidationError):
        make(sources=[])


def test_missing_value_must_have_band_na() -> None:
    with pytest.raises(ValidationError):
        make(value=None, band="green")
    assert make(value=None, band="n/a").band == "n/a"


def test_text_indicator_may_carry_a_band_without_value() -> None:
    assert make(value=None, unit="text", band="amber").band == "amber"


def test_unknown_fields_are_rejected() -> None:
    with pytest.raises(ValidationError):
        make(score=3)


@pytest.mark.parametrize("stamp", ["2026-12-01T00:00:00", "2026-12-01T01:00:00+01:00", "yesterday"])
def test_source_timestamp_must_be_utc(stamp: str) -> None:
    with pytest.raises(ValidationError):
        Source(dataset="x", url="u", retrieved_at=stamp)


def test_source_accepts_utc_offset_notation() -> None:
    assert Source(dataset="x", url="u", retrieved_at="2026-12-01T00:00:00+00:00").url == "u"


@pytest.mark.parametrize(("field", "value"), [("cik", "12345"), ("uei", "abc"), ("country", "che")])
def test_entity_identifiers_are_checked(field: str, value: str) -> None:
    with pytest.raises(ValidationError):
        EntityRef(name="Example Air Cargo Inc.", **{field: value})


def test_finding_carries_schema_version_and_coverage() -> None:
    inds = [make(), make(key="leverage.debt_to_ebitda", value=None, band="n/a")]
    finding = Finding(
        entity=ENTITY,
        indicators=inds,
        flags=["liquidity_watch"],
        coverage=coverage_of(inds),
        generated_at="2026-12-01T00:00:00Z",
    )
    assert finding.coverage == 0.5
    assert finding.schema_version == "1.0"


@pytest.mark.parametrize(
    ("flags", "coverage", "stamp"),
    [
        (["Bad Flag"], 0.5, "2026-12-01T00:00:00Z"),
        (["ok_flag"], 1.5, "2026-12-01T00:00:00Z"),
        (["ok_flag"], 0.5, "2026-12-01"),
    ],
)
def test_invalid_findings_are_rejected(flags: list[str], coverage: float, stamp: str) -> None:
    with pytest.raises(ValidationError):
        Finding(
            entity=ENTITY, indicators=[make()], flags=flags, coverage=coverage, generated_at=stamp
        )


def test_coverage_of_empty_list_is_zero() -> None:
    assert coverage_of([]) == 0.0
