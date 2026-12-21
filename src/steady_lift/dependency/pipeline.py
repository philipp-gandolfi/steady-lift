"""Dependency acquisition and analysis with offline and live data adapters."""

import json
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from steady_lift.core.http import FetchError, HttpClient, utc_now
from steady_lift.core.provenance import Source
from steady_lift.dependency.api import (
    Agency,
    Archive,
    AwardsAPI,
    SourceSettings,
    date_slices,
    resolve_agency,
)
from steady_lift.dependency.awards import Action, Rollup, Vendor, read_actions, rollup
from steady_lift.dependency.config import Thresholds
from steady_lift.dependency.matching import (
    Match,
    Matcher,
    Override,
    cik_of,
    load_overrides,
    normalize,
    similar,
)
from steady_lift.dependency.revenue import Revenue, select_revenue
from steady_lift.dependency.scoring import VendorFinding, score_vendor

EDGARLoader = Callable[[str, str], tuple[dict[str, Any], Source]]


@dataclass(frozen=True)
class Run:
    """Run metadata and reproducible acquisition parameters."""

    agency: Agency
    start: date
    end: date
    generated_at: str
    offline: bool
    top: int
    archives: list[Archive]
    notice: str | None = None

    def actions(self) -> Iterator[Action]:
        """Yield scoped input transactions in archive order."""
        for archive in self.archives:
            yield from read_actions(archive, self.agency.code)


@dataclass(frozen=True)
class Analysis:
    """Ranked findings, evidence, and full-input reconciliation."""

    totals: Rollup
    findings: list[VendorFinding]
    revenues: list[Revenue]
    thresholds: Thresholds


def fiscal_window(year: int) -> tuple[date, date]:
    """Return the inclusive federal fiscal-year action-date window."""
    return date(year - 1, 10, 1), date(year, 9, 30)


def prepare_live(
    settings: SourceSettings, client: HttpClient, code: str, year: int, top: int
) -> Run:
    """Resolve the agency and download all disjoint fiscal-year slices."""
    start, end = fiscal_window(year)
    agency = resolve_agency(client, settings, code)
    api = AwardsAPI(client, settings)
    slices = date_slices(start, end, settings.downloads["initial_batch_months"])
    # USAspending builds the requested archives side by side; collect them afterwards.
    pending = [api.request(agency, first, last) for first, last in slices]
    archives = api.collect_all(pending)
    return Run(agency, start, end, utc_now(), False, top, archives)


class Fixtures:
    """Synthetic, provider-shaped inputs for deterministic offline runs."""

    def __init__(self, root: Path, settings: SourceSettings) -> None:
        self.root = root
        self.settings = settings
        self.directory = root / "tests/fixtures/dependency"
        self.meta = self._json("metadata.json")
        self.stamp = self.meta["retrieved_at"]
        self.tickers = self._json("company_tickers.json")
        self.submissions = self._json("submissions.json")
        self.facts = self._json("companyfacts.json")

    def _json(self, name: str) -> dict[str, Any]:
        return json.loads((self.directory / name).read_text(encoding="utf-8"))

    def run(self, code: str, year: int, top: int) -> Run:
        """Make a synthetic run for the fixture window and verified subtier."""
        if code != self.meta["agency_code"] or year != self.meta["year"]:
            raise ValueError("The offline fixtures cover fiscal year 2025 and subtier 97AS.")
        start, end = fiscal_window(year)
        agency_source = Source(
            dataset="Synthetic demo metadata with verified USAspending subtier",
            url=self.settings.endpoints["agency_codes"],
            retrieved_at=self.stamp,
            note="tests/fixtures/dependency/metadata.json; agency code also verified live.",
        )
        agency = Agency(code, self.meta["agency_name"], self.meta["toptier_name"], agency_source)
        path = self.root / "data/synthetic/synthetic_dependency_actions.csv"
        award_source = Source(
            dataset="Synthetic USAspending Custom Award Download",
            url=self.settings.endpoints["award_submit"],
            retrieved_at=self.stamp,
            note=f"Synthetic fixture data/synthetic/{path.name}; funding subtier {code}.",
        )
        archive = Archive(path, award_source, start, end, self.meta["expected_rows"])
        return Run(agency, start, end, self.stamp, True, top, [archive])

    def load(self, dataset: str, cik: str = "") -> tuple[dict[str, Any], Source]:
        """Read an EDGAR-shaped object from the offline fixture."""
        if dataset == "tickers":
            raw, file = self.tickers, "company_tickers.json"
        elif dataset == "submissions":
            raw, file = self.submissions[cik], "submissions.json"
        elif dataset == "facts":
            raw, file = self.facts[cik], "companyfacts.json"
        else:
            raise ValueError("Unsupported fixture dataset")
        return raw, Source(
            dataset=f"Synthetic SEC EDGAR {dataset}",
            url=self.settings.endpoints["sec_" + dataset].split("{", 1)[0].removesuffix("CIK"),
            retrieved_at=self.stamp,
            note=f"Synthetic fixture tests/fixtures/dependency/{file}"
            + (f"; CIK {cik}." if cik else "."),
        )

    def overrides(self) -> dict[str, Override]:
        """Read synthetic reviewed assignments for the demo."""
        return load_overrides(
            self.root / "data/synthetic/synthetic_dependency_overrides.csv", self.stamp
        )


def _unavailable(match: Match, reason: str) -> Revenue:
    return Revenue(None, [], match.sources[0], reason)


def _filing_source(
    fact: Revenue, raw: dict[str, Any], settings: SourceSettings, cik: str
) -> Source | None:
    chosen = fact.chosen
    if chosen is None:
        return None
    recent = raw.get("filings", {}).get("recent", {})
    accessions = recent.get("accessionNumber", [])
    if chosen.accession not in accessions:
        return None
    index = accessions.index(chosen.accession)
    names = recent.get("primaryDocument", [])
    if index >= len(names) or not names[index] or "/" in names[index] or "?" in names[index]:
        return None
    filename = names[index]
    url = settings.endpoints["sec_filing"].format(
        cik=int(cik), accession=chosen.accession.replace("-", ""), filename=filename
    )
    if fact.source.dataset.startswith("Synthetic "):
        url = fact.source.url
    return Source(
        dataset=fact.source.dataset + " filing locator",
        url=url,
        retrieved_at=fact.source.retrieved_at,
        note=f"{chosen.form} {chosen.accession}, {chosen.taxonomy}:{chosen.tag}, "
        f"{chosen.start} to {chosen.end}.",
    )


def issuer_revenue(
    vendor: Vendor,
    match: Match,
    load: EDGARLoader,
    run: Run,
    settings: SourceSettings,
    thresholds: Thresholds,
    shared_cik: bool,
) -> Revenue:
    """Validate an accepted issuer and select revenue with auditable holdbacks."""
    cik = match.cik
    if cik is None:
        return _unavailable(
            match, "An independently confirmed issuer or revenue record is required."
        )
    if shared_cik:
        return _unavailable(
            match, "Resolve the shared issuer and group boundaries before division."
        )
    try:
        submissions, source = load("submissions", cik)
        match.sources.append(source)
        name = submissions.get("name", "")
        if cik_of(submissions["cik"]) != cik or (
            match.method != "manual_override"
            and (
                not name
                or not thresholds.matching["minimum_score"].contains(
                    similar(normalize(vendor.name), normalize(name))
                )
            )
        ):
            match.cik = None
            match.method = "submissions_conflict"
            match.explanation = "EDGAR submissions did not confirm the candidate issuer identity."
            return _unavailable(match, match.explanation)
        raw, source = load("facts", cik)
        if cik_of(raw["cik"]) != cik:
            raise ValueError("EDGAR companyfacts returned an unexpected CIK")
        selected = select_revenue(
            raw,
            source,
            run.start,
            run.end,
            settings.sec["tags"],
            settings.sec["forms"],
            thresholds.period,
        )
        return Revenue(
            selected.chosen,
            selected.facts,
            selected.source,
            selected.reason,
            _filing_source(selected, submissions, settings, cik),
        )
    except FetchError as error:
        # Preserve the attempted public endpoint and the disposition on the review record.
        source = Source(
            dataset="SEC EDGAR acquisition",
            url=settings.endpoints["sec_facts"].format(cik=cik),
            retrieved_at=run.generated_at,
            note=f"CIK {cik}; {error}.",
        )
        return Revenue(
            None, [], source, "Annual revenue was unavailable from the public SEC endpoints."
        )


def analyze(
    run: Run,
    load: EDGARLoader,
    overrides: dict[str, Override],
    settings: SourceSettings,
    thresholds: Thresholds,
    keys_path: Path,
) -> Analysis:
    """Roll up, map and score the top vendor groups without holding raw actions in memory."""
    totals = rollup(run.actions(), settings.contract_pricing, run.top, keys_path)
    tickers, source = load("tickers", "")
    matcher = Matcher(tickers, source, thresholds.matching)
    matches = [matcher.match(vendor, overrides) for vendor in totals.ranked]
    group_counts = Counter(match.cik for match in matches if match.cik)
    revenues = []
    findings = []
    for rank, (vendor, match) in enumerate(zip(totals.ranked, matches, strict=True), start=1):
        shared = bool(match.cik and group_counts[match.cik] > 1)
        revenue = issuer_revenue(vendor, match, load, run, settings, thresholds, shared)
        revenues.append(revenue)
        findings.append(
            score_vendor(
                vendor,
                rank,
                match,
                revenue,
                thresholds,
                run.generated_at,
                run.start,
                run.end,
                run.agency.source,
                shared_cik=shared,
            )
        )
    return Analysis(totals, findings, revenues, thresholds)
