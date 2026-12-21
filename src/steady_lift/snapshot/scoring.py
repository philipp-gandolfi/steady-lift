"""Compute source-linked indicators and review signals."""

from dataclasses import dataclass
from datetime import date, timedelta
from math import isfinite
from statistics import fmean
from typing import Any

from steady_lift.core.bands import COMPARISONS, assign_band, describe_band
from steady_lift.core.provenance import Source
from steady_lift.core.schema import Band, Indicator, Unit

from .models import Observed
from .providers import Funding
from .xbrl import Statement

SPECS: dict[str, tuple[str, Unit, str]] = {
    "current_ratio": ("Current ratio", "ratio", "A"),
    "cash_runway": ("Cash expense coverage", "quarters", "A"),
    "net_debt_ebitda": ("Net debt / EBITDA", "ratio", "A"),
    "interest_coverage": ("Interest coverage", "ratio", "A"),
    "operating_margin": ("Operating margin", "pct", "A"),
    "margin_trend": ("Three-year margin change (pp)", "pct", "A"),
    "revenue_yoy": ("Revenue growth YoY", "pct", "A"),
    "altman_z": ("Altman Z″", "ratio", "A"),
    "late_filings": ("Late filing notices", "count", "A"),
    "non_reliance": ("Non-reliance filings", "count", "A"),
    "bankruptcy": ("Bankruptcy / receivership filings", "count", "A"),
    "triggering_events": ("Triggering-event filings", "count", "A"),
    "defense_obligations": ("Defense-funded prime obligations", "usd", "B"),
    "defense_share": ("Net obligations / revenue (screening proxy)", "pct", "B"),
    "federal_concentration": ("Largest funding agency share", "pct", "B"),
    "fuel_share": ("Fuel / operating expense", "pct", "C"),
    "fuel_ebit_delta": ("Fuel shock: change in operating income", "usd", "C"),
    "jet_spot": ("Jet fuel spot (USD/gal)", "usd", "C"),
    "jet_mean": ("Jet fuel 52-week mean (USD/gal)", "usd", "C"),
    "jet_deviation": ("Jet fuel vs. 52-week mean", "pct", "C"),
    "brent_spot": ("Brent spot (USD/bbl)", "usd", "C"),
    "brent_mean": ("Brent 52-week mean (USD/bbl)", "usd", "C"),
    "brent_deviation": ("Brent vs. 52-week mean", "pct", "C"),
    "cyber_filings": ("Material cybersecurity filings", "count", "D"),
    "ownership_filings": ("Transactions / control filings", "count", "D"),
    "entity_sdn": ("Potential SDN List name matches, carrier", "count", "D"),
    "parent_sdn": ("Potential SDN List name matches, parent", "count", "D"),
    "aircraft": ("Commercial aircraft", "count", "Capacity"),
    "vessels": ("Commercial vessels", "count", "Capacity"),
    "cargo_feu": ("Commercial volume (FEU)", "count", "Capacity"),
    "capacity_yoy": ("Comparable capacity change YoY", "pct", "Capacity"),
}
BAND_ORDER: list[Band] = ["green", "amber", "red"]


def unique_sources(sources: list[Source] | tuple[Source, ...]) -> list[Source]:
    """Keep evidence in input order while suppressing exact duplicates."""
    return list({(s.dataset, s.url, s.retrieved_at, s.note): s for s in sources}.values())


def _combine(value: float, *observations: Observed) -> Observed | None:
    if not isfinite(value):
        return None
    source_list = [source for observation in observations for source in observation.sources]
    return Observed(value, tuple(unique_sources(source_list)))


def _ratio(a: Observed | None, b: Observed | None, scale: float = 1) -> Observed | None:
    return _combine(a.value / b.value * scale, a, b) if a and b and b.value > 0 else None


def _add(a: Observed | None, b: Observed | None, sign: int = 1) -> Observed | None:
    return _combine(a.value + sign * b.value, a, b) if a and b else None


def statement_observations(
    statement: Statement, prior: Statement | None, parameters: dict[str, Any], model: Source
) -> dict[str, Observed | None]:
    """Calculate financial indicators for one aligned year or trailing year."""
    v = statement.values.get
    assets, liabilities = v("current_assets"), v("current_liabilities")
    cash, revenue, ebit = v("cash"), v("revenue"), v("operating_income")
    opex = v("operating_expenses") or _add(revenue, ebit, -1)
    da = v("da") or _add(v("depreciation"), v("amortization"))
    current_debt = v("all_current_debt") or v("debt_current")
    if v("short_debt") and not v("all_current_debt"):
        current_debt = _add(current_debt, v("short_debt"))
    debt = v("debt") or _add(v("debt_noncurrent"), current_debt)
    if (
        v("short_debt")
        and debt
        and v("debt")
        and not any(source.note.startswith("ifrs-full:Borrowings,") for source in debt.sources)
    ):
        debt = _add(debt, v("short_debt"))
    retained, total_assets, equity = v("retained"), v("assets"), v("equity")
    total_equity = v("total_equity")
    if total_equity is None and v("parent_equity"):
        # Without a tagged consolidated total, parent equity plus any tagged
        # noncontrolling interests is the total; untagged interests count as zero.
        minority = v("noncontrolling_interest")
        total_equity = _add(v("parent_equity"), minority) if minority else v("parent_equity")
    total_liabilities = v("liabilities") or _add(total_assets, total_equity, -1)
    z_inputs = (
        _ratio(_add(assets, liabilities, -1), total_assets),
        _ratio(retained, total_assets),
        _ratio(ebit, total_assets),
        _ratio(equity, total_liabilities),
    )
    z = None
    if all(z_inputs):
        parts = [item for item in z_inputs if item is not None]
        coefficients = parameters["altman_coefficients"]["value"]
        value = sum(
            coefficient * part.value
            for coefficient, part in zip(
                coefficients,
                parts,
                strict=True,
            )
        )
        z = _combine(value, *parts, Observed(0, (model,)))
    growth = None
    if prior and prior.currency == statement.currency:
        days = (statement.end - prior.end).days
        if (
            parameters["annual_window_min_days"]["value"]
            <= days
            <= (parameters["annual_window_max_days"]["value"])
        ):
            growth = _ratio(
                _add(revenue, prior.values.get("revenue"), -1), prior.values.get("revenue"), 100
            )
    fuel = v("fuel")
    shock = parameters["fuel_shock"]["value"]
    return {
        "current_ratio": _ratio(assets, liabilities),
        "cash_runway": _ratio(cash, opex, 4),
        "net_debt_ebitda": _ratio(_add(debt, cash, -1), _add(ebit, da)),
        "interest_coverage": _ratio(ebit, v("interest")),
        "operating_margin": _ratio(ebit, revenue, 100),
        "revenue_yoy": growth,
        "altman_z": z,
        "fuel_share": _ratio(fuel, opex, 100),
        "fuel_ebit_delta": (
            _combine(-fuel.value * shock, fuel) if fuel and statement.currency == "USD" else None
        ),
    }


def margin_change(margins: list[Observed | None], expected: int) -> Observed | None:
    """Subtract the earliest annual margin from the latest across a full history."""
    if len(margins) < expected or any(item is None for item in margins[:expected]):
        return None
    return _add(margins[0], margins[expected - 1], -1)


def funding_observations(
    funding: Funding, code: str, revenue: Observed | None = None
) -> dict[str, Observed | None]:
    """Return signed defense obligations and a positive-net concentration proxy."""
    defense = Observed(float(funding.amounts.get(code, 0)), funding.sources)
    positive = [value for value in funding.amounts.values() if value > 0]
    concentration = (
        Observed(float(max(positive) / sum(positive) * 100), funding.sources) if positive else None
    )
    return {
        "defense_obligations": defense,
        "defense_share": _ratio(defense, revenue, 100),
        "federal_concentration": concentration,
    }


def market_observations(
    prices: dict[date, float],
    asof: date,
    source: Source,
    parameters: dict[str, Any],
) -> tuple[str | None, dict[str, Observed]]:
    """Return the latest published trade-day and its prior daily-window comparison."""
    eligible = {
        day: price for day, price in prices.items() if day <= asof and isfinite(price) and price > 0
    }
    if not eligible:
        return None, {}
    day = max(eligible)
    start = day - timedelta(weeks=parameters["market_window_weeks"]["value"])
    obs = [price for when, price in sorted(eligible.items()) if start <= when < day]
    value = eligible[day]
    points = {"spot": Observed(value, (source,))}
    if len(obs) >= parameters["market_min_observations"]["value"]:
        midpoint = fmean(obs)
        window = source.model_copy(
            update={
                "note": f"{source.note}; {len(obs)} observations from {start} to before {day}.",
            }
        )
        points.update(
            {
                "mean": Observed(midpoint, (window,)),
                "deviation": Observed(100 * (value / midpoint - 1), (window, source)),
            }
        )
    return day.isoformat(), points


@dataclass(frozen=True)
class Scorecard:
    """Construct indicators and assign bands from a single rule table."""

    settings: dict[str, Any]

    def metric(
        self,
        key: str,
        observation: Observed | None,
        period: str | None,
        fallback: list[Source],
        rationale: str = "",
    ) -> Indicator:
        """Build an indicator with linked evidence or a source for missing data."""
        label, unit, _ = SPECS[key]
        rule = self.settings["bands"].get(key)
        value = observation.value if observation and isfinite(observation.value) else None
        band = assign_band(value, rule)
        if value is None:
            reason = "Comparable public inputs are unavailable."
        elif rule:
            reason = describe_band(value, band, rule)
        else:
            reason = rationale or "Reported as context."
        return Indicator(
            key=key,
            label=label,
            value=value,
            unit=unit,
            period=period,
            band=band,
            rationale=reason,
            sources=unique_sources(observation.sources)
            if value is not None and observation
            else fallback,
        )

    def section_bands(self, indicators: list[Indicator]) -> dict[str, Band]:
        """Use the most adverse defined band in each section without imputing gaps."""
        sections: dict[str, Band] = {}
        for section in "ABCD":
            bands = [
                item.band
                for item in indicators
                if SPECS[item.key][2] == section and item.band != "n/a"
            ]
            sections[section] = max(bands, key=BAND_ORDER.index) if bands else "n/a"
        return sections

    def flags(self, indicators: list[Indicator], new_cyber: int) -> list[str]:
        """Evaluate the configured review rules against comparable current observations."""
        by_key = {item.key: item.value for item in indicators}
        by_key["cyber_filings"] = new_cyber
        flags = []
        for flag, rule in self.settings["watch"].items():
            value = (
                sum(
                    item.band == "red" and item.key not in {"jet_deviation", "brent_deviation"}
                    for item in indicators
                )
                if flag == "multiple_red_bands"
                else by_key.get(rule["indicator"])
            )
            if value is not None and COMPARISONS[rule["direction"]](value, rule["value"]):
                flags.append(flag)
        return sorted(flags)
