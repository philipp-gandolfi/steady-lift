"""Collect provider data, calculate snapshots, and preserve a prior-run comparison."""

import csv
import json
import logging
import re
from collections.abc import Callable, Sequence
from datetime import date
from itertools import pairwise
from pathlib import Path
from typing import Any, TypeVar

import xlrd
import yaml
from pydantic import BaseModel, ValidationError

from steady_lift.core.bands import load_thresholds
from steady_lift.core.http import FetchError, HttpClient, utc_now
from steady_lift.core.provenance import Source
from steady_lift.core.schema import EntityRef, Indicator

from .models import (
    Capacity,
    Change,
    Identity,
    Observed,
    Partner,
    Portfolio,
    Snapshot,
    fixture_source,
    verified_stamp,
)
from .providers import Providers, count_events, federal_years, name_key
from .scoring import (
    SPECS,
    Scorecard,
    funding_observations,
    margin_change,
    market_observations,
    statement_observations,
    unique_sources,
)
from .xbrl import CompanyFacts, Statement

T = TypeVar("T")
Row = TypeVar("Row", bound=BaseModel)
LOG = logging.getLogger(__name__)


def read_rows(path: Path, model: type[Row]) -> list[Row]:
    """Read, trim, and validate a typed CSV."""
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        return [
            model.model_validate(
                {
                    key: value.strip()
                    for key, value in row.items()
                    if key and value and value.strip()
                }
            )
            for row in reader
        ]


def slug_for(name: str) -> str:
    """Form a stable relative URL path for a named partner."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    if not slug:
        raise ValueError("Partner name must contain an ASCII letter or number")
    return slug


def _attempt(label: str, measure: Callable[[], T], default: T) -> T:
    try:
        return measure()
    except (FetchError, OSError, KeyError, TypeError, ValueError, csv.Error, xlrd.XLRDError) as exc:
        # Provider errors can contain URLs and unpublished credential redirects.
        detail = str(exc) if isinstance(exc, FetchError) else type(exc).__name__
        LOG.warning("%s unavailable (%s)", label, detail)
        return default


def _observation(text: str, url: str, timestamp: str, note: str = "") -> Source:
    return Source(dataset=text, url=url, retrieved_at=timestamp, note=note)


def _fingerprint(indicator: Indicator) -> str:
    if indicator.value is None:
        return "Unavailable"
    return f"{indicator.value:,.6g} · {indicator.period or 'undated'} · {indicator.band}"


def compare(current: Sequence[Indicator], flags: list[str], old: Snapshot | None) -> list[Change]:
    """Identify exact value or band changes; active watch flags have their own summary."""
    if old is None:
        return []
    changes = []
    prior = {item.key: item for item in old.indicators}
    latest = {item.key: item for item in current}
    for key in dict.fromkeys([*latest, *prior]):
        item = latest.get(key)
        previous = prior.get(key)
        before = (previous.value, previous.band) if previous else (None, "n/a")
        after = (item.value, item.band) if item else (None, "n/a")
        old_label = _fingerprint(previous) if previous else "Unavailable"
        new_label = _fingerprint(item) if item else "Unavailable"
        if before != after:
            refs = unique_sources(
                [*(previous.sources if previous else []), *(item.sources if item else [])]
            )
            changes.append(
                Change(
                    label=(item or previous).label,
                    before=old_label,
                    after=new_label,
                    sources=refs,
                    before_indicator=previous,
                    after_indicator=item,
                )
            )
    return changes


class Builder:
    """Build a portfolio from independent provider observations."""

    def __init__(
        self,
        providers: Providers,
        rules: dict[str, Any],
        stamp: str,
        offline: bool,
        identities: list[Identity],
        capacity: list[Capacity],
    ) -> None:
        self.providers = providers
        self.rules = rules
        self.score = Scorecard(rules)
        self.stamp = stamp
        self.day = date.fromisoformat(stamp[:10])
        self.offline = offline
        self.identities = {record.name: record for record in identities}
        self.capacity = capacity
        self.market = {
            series: _attempt(f"EIA {series}", lambda series=series: providers.prices(series), None)
            for series in ("jet", "brent")
        }
        self.sdn = _attempt("OFAC SDN", providers.sanctions, None)

    @property
    def params(self) -> dict[str, Any]:
        """Return the run's effective method parameters."""
        return self.rules["parameters"]

    def parameter(self, key: str) -> Any:
        """Return an individual parameter value."""
        return self.params[key]["value"]

    def _catalog(self, partner: Partner) -> Source:
        if self.offline:
            return fixture_source(
                Path("data/synthetic/synthetic_partners.csv"),
                self.stamp,
                "Synthetic legal-operator metadata.",
            )
        return _observation(
            "Public partner register",
            partner.source_url,
            verified_stamp(partner.verified_on, f"Partner {partner.name}"),
            "Contract-holder evidence; active carriage is not inferred.",
        )

    def _financial(
        self,
        partner: Partner,
        cik: str | None,
        current: dict[str, Indicator],
        catalog: Source,
    ) -> tuple[list[Statement], list[Indicator]]:
        if not cik or not partner.is_filer:
            return [], []
        data = _attempt(
            f"{partner.name} companyfacts", lambda: self.providers.companyfacts(cik), None
        )
        if data is None:
            return [], []
        facts, source = data
        mapper = CompanyFacts(
            facts, source, self.day, partner.filer_type, partner.mode, self.params
        )
        annual = mapper.annual()
        ttm = mapper.ttm(annual)
        years = self.parameter("financial_years")
        model = _observation(
            "Altman Z″ non-manufacturer formula",
            self.providers.config["altman"],
            self.stamp
            if self.offline
            else f"{self.providers.config['altman_checked_on']}T00:00:00Z",
        )
        shock = self.parameter("fuel_shock")
        fuel_case = (
            f"Change in EBIT for a {shock:.0%} fuel-price increase at fixed volumes "
            "with no hedges or pass-through."
        )
        history: list[Indicator] = []
        margins = []
        for index, year in enumerate(annual[:years]):
            preceding = annual[index + 1] if index + 1 < len(annual) else None
            values = statement_observations(year, preceding, self.params, model)
            margins.append(values["operating_margin"])
            for key, value in values.items():
                metric = self.score.metric(
                    key,
                    value,
                    year.label,
                    [source],
                    fuel_case if key == "fuel_ebit_delta" else "",
                )
                history.append(metric)
                if index == 0:
                    current[key] = metric
        if ttm:
            for key, value in statement_observations(ttm, None, self.params, model).items():
                if value is not None:
                    current[key] = self.score.metric(
                        key,
                        value,
                        ttm.label,
                        [source],
                        fuel_case if key == "fuel_ebit_delta" else "",
                    )
        if annual:
            full_span = annual[:years]
            successive = all(
                self.parameter("annual_window_min_days")
                <= (a.end - b.end).days
                <= self.parameter("annual_window_max_days")
                for a, b in pairwise(full_span)
            )
            consistent = len({year.currency for year in full_span}) == 1
            trend = margin_change(margins, years) if successive and consistent else None
            span = f"{full_span[-1].end.year}–{full_span[0].end.year}"
            current["margin_trend"] = self.score.metric(
                "margin_trend",
                trend,
                span,
                [source, catalog],
            )
        return annual, history

    def _funding(
        self,
        partner: Partner,
        identity: Identity | None,
        slug: str,
        annual: list[Statement],
        current: dict[str, Indicator],
    ) -> tuple[str | None, list[Indicator], list[Source]]:
        match = _attempt(
            f"{partner.name} recipient identity",
            lambda: self.providers.recipient(partner, identity, slug),
            None,
        )
        if match is None:
            return None, [], []
        _, uei, id_sources = match
        defense = self.providers.config["usaspending"]["defense_code"]
        history: list[Indicator] = []
        periods = federal_years(self.day, self.parameter("federal_years"))
        computed = {}
        for index, (start, end) in enumerate(periods):
            funding = _attempt(
                f"{partner.name} federal FY{end.year} obligations",
                lambda start=start, end=end: self.providers.funding(match, start, end, slug),
                None,
            )
            computed[(start, end)] = funding
            for key in ("defense_obligations", "federal_concentration"):
                observations = funding_observations(funding, defense) if funding else {}
                metric = self.score.metric(
                    key, observations.get(key), f"Federal FY{end.year}", id_sources
                )
                history.append(metric)
                if index == 0:
                    current[key] = metric
        for index, year in enumerate(annual[: self.parameter("financial_years")]):
            revenue = year.values.get("revenue") if year.currency == "USD" else None
            if not revenue or revenue.value <= 0:
                continue
            key = "defense_share"
            period = (year.start, year.end)
            funding = computed.get(period)
            if period not in computed:
                funding = _attempt(
                    f"{partner.name} matched {year.label} obligations",
                    lambda period=period: self.providers.funding(match, *period, slug),
                    None,
                )
            observation = funding_observations(funding, defense, revenue)[key] if funding else None
            metric = self.score.metric(
                key,
                observation,
                year.label,
                id_sources,
                "Prime obligations divided by revenue for the same dates.",
            )
            history.append(metric)
            if index == 0:
                current[key] = metric
        return uei, history, id_sources

    def _capacity(
        self,
        partner: Partner,
        current: dict[str, Indicator],
        catalog: Source,
    ) -> list[Indicator]:
        history = []
        if not partner.is_filer:
            return history
        metrics = {
            "air": ["aircraft"],
            "sea": ["vessels", "cargo_feu"],
            "multimodal": ["aircraft", "vessels", "cargo_feu"],
        }
        for key in metrics[partner.mode]:
            data = sorted(
                (
                    row
                    for row in self.capacity
                    if row.name == partner.name
                    and row.metric == key
                    and date.fromisoformat(row.as_of) <= self.day
                ),
                key=lambda row: row.as_of,
                reverse=True,
            )
            for index, row in enumerate(data):
                source = (
                    _observation(
                        "Commercial issuer disclosure",
                        row.source_url,
                        verified_stamp(row.verified_on, f"Capacity of {row.name} on {row.as_of}"),
                        row.note,
                    )
                    if not self.offline
                    else fixture_source(
                        Path("data/synthetic/synthetic_capacity.csv"), self.stamp, row.note
                    )
                )
                indicator = self.score.metric(
                    key, Observed(row.value, (source,)), row.as_of, [catalog], row.note
                )
                history.append(indicator)
                if index == 0:
                    current[key] = indicator
            if (
                len(data) >= 2
                and data[1].value > 0
                and self.parameter("annual_window_min_days")
                <= (date.fromisoformat(data[0].as_of) - date.fromisoformat(data[1].as_of)).days
                <= self.parameter("annual_window_max_days")
            ):
                first, second = [item for item in history if item.key == key][:2]
                if "capacity_yoy" not in current:
                    growth = (data[0].value / data[1].value - 1) * 100
                    current["capacity_yoy"] = self.score.metric(
                        "capacity_yoy",
                        Observed(growth, tuple(first.sources + second.sources)),
                        data[0].as_of,
                        [catalog],
                        f"Year-over-year: {first.label.lower()}.",
                    )
        return history

    def build_partner(self, partner: Partner, old: Snapshot | None) -> Snapshot:
        """Calculate one legal operator's independent report."""
        catalog = self._catalog(partner)
        slug = slug_for(partner.name)
        identity = self.identities.get(partner.name)
        cik = _attempt(f"{partner.name} CIK", lambda: self.providers.cik(partner), None)
        current: dict[str, Indicator] = {}
        annual, history = self._financial(partner, cik, current, catalog)
        uei, federal_history, identity_sources = self._funding(
            partner,
            identity,
            slug,
            annual,
            current,
        )
        history += federal_history + self._capacity(partner, current, catalog)
        events = []
        prior_ids = {event.accession for event in old.events} if old else set()
        new_cyber = 0
        if cik and partner.filer_type == "sec_10k":
            months = self.parameter("filings_window_months")
            result = _attempt(
                f"{partner.name} filing history",
                lambda: self.providers.filings(cik, self.day, months),
                None,
            )
            if result is not None:
                events, pages = result
                period = f"{months} months to {self.day}"
                selections = {
                    "late_filings": lambda e: e.form.startswith("NT "),
                    "non_reliance": lambda e: "4.02" in e.items,
                    "bankruptcy": lambda e: "1.03" in e.items,
                    "triggering_events": lambda e: "2.04" in e.items,
                    "cyber_filings": lambda e: "1.05" in e.items,
                    "ownership_filings": lambda e: bool({"2.01", "5.01"}.intersection(e.items)),
                }
                for key, count in count_events(events).items():
                    matched = tuple(event.source for event in events if selections[key](event))
                    current[key] = self.score.metric(
                        key,
                        Observed(count, matched or tuple(pages)),
                        period,
                        pages,
                    )
                observed_before = old and any(
                    item.key == "cyber_filings" and item.value is not None
                    for item in old.indicators
                )
                if observed_before:
                    new_cyber = sum(
                        "1.05" in event.items and event.accession not in prior_ids
                        for event in events
                    )
        if partner.is_filer:
            for series, result in self.market.items():
                if result is not None:
                    prices, ref = result
                    period, observations = market_observations(prices, self.day, ref, self.params)
                    for key in ("spot", "mean", "deviation"):
                        metric = f"{series}_{key}"
                        current[metric] = self.score.metric(
                            metric, observations.get(key), period, [ref]
                        )
        if self.sdn is not None:
            names, ref = self.sdn
            for key, name in (("entity_sdn", partner.name), ("parent_sdn", partner.parent)):
                if name:
                    value = int(name_key(name) in names)
                    reason = (
                        "Name match for manual review."
                        if value
                        else "No exact primary-name candidate in this list."
                    )
                    current[key] = self.score.metric(
                        key,
                        Observed(value, (ref, catalog)),
                        ref.retrieved_at[:10],
                        [ref],
                        reason,
                    )
        indicators = []
        for key in SPECS:
            if key == "aircraft" and partner.mode == "sea":
                continue
            if key in {"vessels", "cargo_feu"} and partner.mode == "air":
                continue
            metric = current.get(key)
            if metric is None:
                # Unavailable indicators still identify the source of the scope or gap.
                metric = self.score.metric(key, None, None, [catalog])
            indicators.append(metric)
        flags = self.score.flags(indicators, new_cyber)
        coverage_ref = _observation(
            "Coverage definition", self.providers.config["coverage_method"], self.stamp
        )
        if identity and (identity.parent_source_url or identity.uei_source_url):
            checked = (
                self.stamp
                if self.offline
                else verified_stamp(identity.verified_on, f"Identity of {identity.name}")
            )
            if identity.parent_source_url:
                identity_sources.append(
                    _observation("Parent identification", identity.parent_source_url, checked)
                )
            if identity.uei_source_url:
                identity_sources.append(
                    _observation("Recipient identifier", identity.uei_source_url, checked)
                )
        known = sum(item.value is not None for item in indicators)
        return Snapshot(
            entity=EntityRef(
                name=partner.name,
                cik=cik,
                uei=uei,
                parent=partner.parent,
                country=partner.country,
                filer_type=partner.filer_type,
            ),
            slug=slug,
            mode=partner.mode,
            programs=partner.programs,
            parent_cik=partner.parent_cik,
            parent_country=identity.parent_country if identity and partner.parent else None,
            identity_sources=unique_sources([catalog, *identity_sources]),
            indicators=indicators,
            history=history,
            events=events,
            flags=flags,
            coverage=known / len(indicators),
            coverage_sources=[coverage_ref, catalog],
            generated_at=self.stamp,
            section_bands=self.score.section_bands(indicators),
            changes=compare(indicators, flags, old),
            comparison_status=(
                f"Compared with {old.generated_at[:10]}."
                if old is not None
                else "No comparable previous run."
            ),
        )


def _previous(path: Path, mode: str, stamp: str) -> dict[str, Snapshot]:
    if not path.is_file():
        return {}
    try:
        prior = Portfolio.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValidationError):
        LOG.warning("Previous findings could not be read")
        return {}
    if prior.mode != mode or prior.generated_at[:10] > stamp[:10]:
        LOG.warning("Previous findings have a different scope or a later date")
        return {}
    return {result.slug: result for result in prior.findings}


def build(root: Path, universe: Path, previous: Path, offline: bool) -> Portfolio:
    """Build an offline or live portfolio at the operator's selected entry point."""
    fixture_dir = root / "tests/fixtures/snapshot"
    synthetic = root / "data/synthetic"
    inputs = synthetic if offline else universe.parent
    stamp = (
        json.loads((fixture_dir / "metadata.json").read_text(encoding="utf-8"))["as_of"]
        if offline
        else utc_now()
    )
    config = yaml.safe_load((root / "config/sources.yaml").read_text(encoding="utf-8"))["snapshot"]
    rules = load_thresholds(root / "config/thresholds.yaml", "snapshot")
    client = None if offline else HttpClient(root=root)
    provider = Providers(config, fixture_dir, stamp, client)
    prefix = "synthetic_" if offline else ""
    sidecar = inputs / f"{prefix}identities.csv"
    capacity_path = inputs / f"{prefix}capacity.csv"
    identities = read_rows(sidecar, Identity) if sidecar.is_file() else []
    capacity = read_rows(capacity_path, Capacity) if capacity_path.is_file() else []
    partners = read_rows(inputs / "synthetic_partners.csv" if offline else universe, Partner)
    slugs = [slug_for(partner.name) for partner in partners]
    if not slugs or len(slugs) != len(set(slugs)):
        raise ValueError("Universe must contain partners with distinct report URLs")
    builder = Builder(provider, rules, stamp, offline, identities, capacity)
    mode = "offline" if offline else "live"
    prior = _previous(fixture_dir / "previous_findings.json" if offline else previous, mode, stamp)
    findings = [
        builder.build_partner(partner, prior.get(slug_for(partner.name)))
        for partner in sorted(partners, key=lambda row: row.name.casefold())
    ]
    if not any(item.value is not None for row in findings for item in row.indicators):
        raise FetchError("No source metrics available; the existing report was preserved")
    count = rules["parameters"]["federal_years"]["value"]
    fed = federal_years(builder.day, count)
    window = f"Federal FY{fed[-1][1].year}–FY{fed[0][1].year}; issuer and market dates vary."
    return Portfolio(generated_at=stamp, mode=mode, data_window=window, findings=findings)
