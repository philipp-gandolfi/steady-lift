"""USAspending Custom Award Download and EDGAR adapters."""

import csv
import logging
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

import yaml
from dateutil.relativedelta import relativedelta
from pydantic import BaseModel, PositiveFloat, PositiveInt

from steady_lift.core.http import FetchError, HttpClient
from steady_lift.core.provenance import Source

log = logging.getLogger(__name__)

AWARD_FIELDS = [
    "contract_transaction_unique_key",
    "action_date",
    "funding_sub_agency_code",
    "recipient_uei",
    "recipient_name",
    "recipient_parent_uei",
    "recipient_parent_name",
    "federal_action_obligation",
    "type_of_contract_pricing_code",
    "type_of_contract_pricing",
    "sole_proprietorship",
    "organizational_type",
]


class SourceSettings(BaseModel):
    """Source endpoints, transport settings and field policy for SL-B."""

    endpoints: dict[str, str]
    cache: dict[str, PositiveFloat]
    downloads: dict[str, PositiveInt]
    contract_pricing: dict[str, list[str]]
    sec: dict[str, Any]


@dataclass(frozen=True)
class Agency:
    """Verified USAspending subtier and its top-tier name."""

    code: str
    name: str
    toptier: str
    source: Source


@dataclass(frozen=True)
class Archive:
    """Transaction download for one inclusive date slice."""

    path: Path
    source: Source
    start: date
    end: date
    expected_rows: int | None = None


@dataclass(frozen=True)
class PendingArchive:
    """A Custom Award Download that USAspending builds on its side."""

    name: str
    url: str
    query: dict[str, Any]
    agency_code: str
    start: date
    end: date


def fetch_json(
    client: HttpClient, url: str, *, ttl: float = 0, payload: dict[str, Any] | None = None
) -> tuple[dict[str, Any], str]:
    """Get a JSON object and its capture time; cache only when a time to live is given."""
    response = client.fetch(url, payload, cache=bool(ttl), ttl_seconds=ttl or None)
    data = response.json()
    if not isinstance(data, dict):
        if ttl:
            client.invalidate(url, payload)
        raise FetchError("Public endpoint did not return a JSON object")
    return data, response.retrieved_at


def load_sources(path: Path) -> SourceSettings:
    """Read and validate the dependency section of sources.yaml."""
    return SourceSettings.model_validate(
        yaml.safe_load(path.read_text(encoding="utf-8"))["dependency"]
    )


def resolve_agency(client: HttpClient, settings: SourceSettings, code: str) -> Agency:
    """Resolve the exact subtier from the Treasury-maintained agency crosswalk."""
    url = settings.endpoints["agency_codes"]
    capture = client.download(url, ttl_seconds=settings.cache["agency_seconds"])
    with capture.path.open(encoding="utf-8-sig", newline="") as stream:
        found = {
            (row["SUBTIER NAME"], row["AGENCY NAME"])
            for row in csv.DictReader(stream)
            if row["SUBTIER CODE"] == code and row["SUBTIER NAME"] and row["AGENCY NAME"]
        }
    if len(found) != 1:
        raise ValueError(f"Subtier {code} is missing or ambiguous in the USAspending crosswalk")
    name, toptier = found.pop()
    return Agency(
        code,
        name,
        toptier,
        Source(
            dataset="USAspending agency codes",
            url=url,
            retrieved_at=capture.retrieved_at,
            note=f"SUBTIER CODE={code}",
        ),
    )


def date_slices(start: date, end: date, months: int) -> list[tuple[date, date]]:
    """Partition an inclusive date window into disjoint, calendar-month slices."""
    slices = []
    while start <= end:
        next_month = start.replace(day=1) + relativedelta(months=months)
        slices.append((start, min(end, next_month - timedelta(days=1))))
        start = next_month
    return slices


class AwardsAPI:
    """Fetch prime contract transactions funded by one USAspending subtier."""

    def __init__(self, client: HttpClient, settings: SourceSettings) -> None:
        self.client = client
        self.settings = settings

    def archive(self, agency: Agency, start: date, end: date) -> Archive:
        """Submit, poll and cache one Custom Award Download archive."""
        return self.collect_all([self.request(agency, start, end)])[0]

    def request(self, agency: Agency, start: date, end: date) -> PendingArchive:
        """Ask USAspending to build one archive; the build continues on its side."""
        cfg = self.settings
        submit = cfg.endpoints["award_submit"]
        query = {
            "filters": {
                "prime_award_types": ["A", "B", "C", "D"],
                "date_type": "action_date",
                "date_range": {"start_date": start.isoformat(), "end_date": end.isoformat()},
                "agencies": [
                    {
                        "type": "funding",
                        "tier": "subtier",
                        "name": agency.name,
                        "toptier_name": agency.toptier,
                    }
                ],
            },
            "columns": AWARD_FIELDS,
            "file_format": "csv",
        }
        job, _ = fetch_json(self.client, submit, ttl=cfg.cache["archive_seconds"], payload=query)
        try:
            name = job["file_name"]
            url = job["file_url"]
            folder = cfg.endpoints["award_files"]
            if not isinstance(name, str) or not name.endswith(".zip") or url != folder + name:
                raise FetchError("USAspending returned an unexpected archive location")
            if not all(char.isalnum() or char in "-_." for char in name):
                raise FetchError("USAspending returned an invalid archive name")
        except (KeyError, FetchError):
            self.client.invalidate(submit, query)
            raise
        log.info("USAspending: requested %s for %s to %s", name, start, end)
        return PendingArchive(name, url, query, agency.code, start, end)

    def collect_all(self, pending: list[PendingArchive]) -> list[Archive]:
        """Download every requested archive once USAspending has built it.

        All archives share one deadline. USAspending keeps building what was requested,
        and a later run that asks for the same slices gets the same archives back.
        """
        cfg = self.settings
        ttl = cfg.cache["archive_seconds"]
        done: dict[int, Archive] = {}
        last: dict[int, dict[str, Any]] = {}
        started = self.client.monotonic()
        deadline = started + cfg.downloads["deadline_seconds"]
        next_note = started
        while True:
            for index, job in enumerate(pending):
                if index in done:
                    continue
                try:
                    capture = self.client.cached(job.url, ttl_seconds=ttl)
                    expected = None
                    if capture is None:
                        last[index] = data = self._status(job)
                        if data["status"] != "finished":
                            continue
                        count = data.get("total_rows")
                        expected = int(count) if count is not None else None
                        began = self.client.monotonic()
                        log.info("USAspending: downloading %s", job.name)
                        capture = self.client.download(job.url, ttl_seconds=ttl)
                        log.info(
                            "USAspending: %s saved, %s bytes in %.0f s",
                            job.name,
                            capture.path.stat().st_size,
                            self.client.monotonic() - began,
                        )
                except (KeyError, FetchError):
                    self.client.invalidate(cfg.endpoints["award_submit"], job.query)
                    raise
                done[index] = self._archive(job, capture.path, capture.retrieved_at, expected)
            if len(done) == len(pending):
                return [done[index] for index in range(len(pending))]
            now = self.client.monotonic()
            waiting = [(pending[i], last.get(i, {})) for i in range(len(pending)) if i not in done]
            if now >= deadline:
                first, data = waiting[0]
                raise FetchError(
                    f"USAspending is still building {len(waiting)} of {len(pending)} archives; "
                    f"the first is {first.name} for {first.start} to {first.end} "
                    f"(status {data.get('status')!r}, {data.get('seconds_elapsed')} s on the "
                    "server). It keeps building them: run again later to collect them."
                )
            if now >= next_note:
                log.info(
                    "USAspending: %s of %s archives ready; %s",
                    len(done),
                    len(pending),
                    ", ".join(
                        f"{job.start:%Y-%m} {data.get('status', 'waiting')}"
                        for job, data in waiting
                    ),
                )
                next_note += 60
            self.client.pause(cfg.downloads["poll_interval_seconds"])

    def _status(self, job: PendingArchive) -> dict[str, Any]:
        url = self.settings.endpoints["award_status"] + "?" + urlencode({"file_name": job.name})
        data, _ = fetch_json(self.client, url)
        status = data["status"]
        if status == "finished":
            if data.get("file_url") != job.url:
                raise FetchError("USAspending archive URL changed during processing")
            log.info("USAspending %s: finished, %s rows", job.name, data.get("total_rows"))
        elif status not in {"ready", "running", "queued"}:
            raise FetchError(f"USAspending could not build {job.name}: {data.get('message')}")
        return data

    def _archive(
        self, job: PendingArchive, path: Path, retrieved_at: str, expected: int | None
    ) -> Archive:
        source = Source(
            dataset="USAspending Custom Award Download",
            url=job.url,
            retrieved_at=retrieved_at,
            note=f"Funding subtier {job.agency_code}, action dates {job.start} to "
            f"{job.end}, prime contract types A–D.",
        )
        return Archive(path, source, job.start, job.end, expected)


class SECAPI:
    """Retrieve cached SEC ticker, submissions and companyfacts JSON."""

    def __init__(self, client: HttpClient, settings: SourceSettings) -> None:
        self.client = client
        self.settings = settings

    def uri(self, dataset: str, cik: str = "") -> str:
        """Return the configured source URL for one SEC endpoint."""
        return self.settings.endpoints["sec_" + dataset].format(cik=cik)

    def load(self, dataset: str, cik: str = "") -> tuple[dict[str, Any], Source]:
        """Load the JSON object and its capture provenance."""
        url = self.uri(dataset, cik)
        raw, retrieved_at = fetch_json(self.client, url, ttl=self.settings.cache["sec_seconds"])
        source = Source(dataset="SEC EDGAR " + dataset, url=url, retrieved_at=retrieved_at)
        return raw, source


def is_https(url: str) -> bool:
    """Check that a provenance URL can safely be rendered as an HTTPS link."""
    target = urlsplit(url)
    return target.scheme == "https" and bool(target.hostname) and target.username is None
