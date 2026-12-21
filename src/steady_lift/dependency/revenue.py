"""Annual, consolidated EDGAR revenue selection with explicit window alignment."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel

from steady_lift.core.provenance import Source
from steady_lift.dependency.config import Cutoff


class RevenueFact(BaseModel):
    """One considered EDGAR fact with exact monetary value and dates."""

    taxonomy: str
    tag: str
    unit: str
    value: Decimal
    start: date
    end: date
    filed: date
    form: str
    accession: str
    overlap_days: int
    outcome: str = "eligible"


@dataclass(frozen=True)
class Revenue:
    """Preferred available USD fact, alternatives, and source provenance."""

    chosen: RevenueFact | None
    facts: list[RevenueFact]
    source: Source
    reason: str
    filing: Source | None = None


def _fact(
    raw: Mapping[str, Any], taxonomy: str, tag: str, unit: str, start: date, end: date
) -> RevenueFact | None:
    try:
        first, last = date.fromisoformat(raw["start"]), date.fromisoformat(raw["end"])
        filed = date.fromisoformat(raw["filed"])
        value = Decimal(str(raw["val"]))
        overlap = (min(end, last) - max(start, first)).days + 1
        if not value.is_finite() or overlap <= 0:
            return None
        return RevenueFact(
            taxonomy=taxonomy,
            tag=tag,
            unit=unit,
            value=value,
            start=first,
            end=last,
            filed=filed,
            form=raw["form"],
            accession=raw["accn"],
            overlap_days=overlap,
        )
    except (KeyError, TypeError, ValueError, InvalidOperation):
        return None


def select_revenue(
    raw: dict[str, Any],
    source: Source,
    start: date,
    end: date,
    tags: dict[str, list[str]],
    forms: list[str],
    cutoffs: dict[str, Cutoff],
) -> Revenue:
    """Choose annual USD revenue by overlap, then amendment and tag priority."""
    facts: list[RevenueFact] = []
    priorities = {
        (taxonomy, tag): index
        for taxonomy, candidates in tags.items()
        for index, tag in enumerate(candidates)
    }
    captured = date.fromisoformat(source.retrieved_at[:10])
    for taxonomy, tag in priorities:
        concept = raw.get("facts", {}).get(taxonomy, {}).get(tag, {})
        for unit, candidates in concept.get("units", {}).items():
            for candidate in candidates:
                fact = _fact(candidate, taxonomy, tag, unit, start, end)
                if fact is None:
                    continue
                length = (fact.end - fact.start).days + 1
                if (
                    fact.form not in forms
                    or fact.filed > captured
                    or fact.filed < fact.end
                    or not cutoffs["minimum_annual_days"].contains(length)
                    or not cutoffs["maximum_annual_days"].contains(length)
                ):
                    fact.outcome = "nonqualifying_period_or_form"
                elif not cutoffs["minimum_overlap_days"].contains(fact.overlap_days):
                    fact.outcome = "insufficient_overlap"
                facts.append(fact)

    def order(fact: RevenueFact) -> tuple[Any, ...]:
        return (
            -fact.overlap_days,
            abs((fact.end - end).days),
            -fact.end.toordinal(),
            -fact.filed.toordinal(),
            priorities[fact.taxonomy, fact.tag],
            fact.unit,
            fact.accession,
            fact.value,
        )

    facts.sort(key=order)
    eligible = [fact for fact in facts if fact.outcome == "eligible"]
    if not eligible:
        return Revenue(None, facts, source, "No annual filing covered enough of the federal year.")
    first = eligible[0]
    period = (first.start, first.end)
    chosen = None
    for fact in eligible:
        if (fact.start, fact.end) != period:
            fact.outcome = "different_annual_period"
        elif fact.unit != "USD":
            fact.outcome = "non_usd"
        elif chosen is None:
            if fact.value <= 0:
                fact.outcome = "nonpositive_usd"
                return Revenue(
                    None, facts, source, "The selected annual USD revenue fact is nonpositive."
                )
            chosen = fact
            fact.outcome = "selected"
        else:
            fact.outcome = "alternative_usd"
    reason = (
        "Consolidated annual USD revenue from EDGAR companyfacts."
        if chosen is not None
        else "The best-aligned annual filing has no supported USD revenue fact."
    )
    return Revenue(chosen, facts, source, reason)
