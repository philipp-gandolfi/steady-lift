"""Public provider adapters and the same parsers over offline fixtures."""

import csv
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from io import StringIO
from pathlib import Path
from typing import Any

import xlrd
from dateutil.relativedelta import relativedelta

from steady_lift.core.http import FetchError, HttpClient, Response
from steady_lift.core.provenance import Source

from .models import Event, Identity, Partner

ITEM_PATTERN = re.compile(r"(?<![\d.])\d\.\d{2}(?![\d.])")
RELEVANT_ITEMS = {"1.03", "1.05", "2.01", "2.04", "4.02", "5.01"}
TICKER_TITLE = re.compile(r"[^A-Z\d]+")


def name_key(name: str) -> str:
    """Fold case, accents, and punctuation while retaining legal-name tokens."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return TICKER_TITLE.sub(" ", ascii_name.upper()).strip()


def public_source(dataset: str, url: str, response: Response, note: str = "") -> Source:
    """Build provenance using the actual retrieval time, even on a cache hit."""
    return Source(dataset=dataset, url=url, retrieved_at=response.retrieved_at, note=note)


def find_cik(directory: dict[str, Any], entity: str) -> str | None:
    """Accept a ticker-directory match only for one unambiguous legal name."""
    matches = {
        f"{row['cik_str']:010d}"
        for row in directory.values()
        if name_key(row.get("title", "")) == name_key(entity)
    }
    return next(iter(matches)) if len(matches) == 1 else None


def _filing_rows(block: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    keys = ("accessionNumber", "filingDate", "form", "items")
    arrays = [block.get(key) for key in keys]
    if any(not isinstance(column, list) for column in arrays):
        raise FetchError("Incomplete SEC filing index, including the item list")
    if len({len(column) for column in arrays}) != 1:
        raise FetchError("SEC filing index columns have different lengths")
    return list(zip(*arrays, strict=True))


def filing_events(
    records: list[tuple[dict[str, Any], Source]], asof: date, months: int
) -> list[Event]:
    """Extract distinct, dated NT and selected 8-K events from the public index."""
    since = asof - relativedelta(months=months)
    events = {}
    for block, source in records:
        for accession, filed, form, items in _filing_rows(block):
            if not since <= date.fromisoformat(filed) <= asof:
                continue
            codes = sorted(set(ITEM_PATTERN.findall(items or "")) & RELEVANT_ITEMS)
            normalized = form.removesuffix("/A")
            is_late_notice = normalized in {"NT 10-K", "NT 10-Q"}
            if is_late_notice or (normalized == "8-K" and codes):
                evidence = source.model_copy(update={"note": f"{form}, {filed}, {accession}."})
                events[accession] = Event(
                    accession=accession,
                    filed=filed,
                    form=normalized,
                    items=codes if normalized == "8-K" else [],
                    source=evidence,
                )
    return sorted(events.values(), key=lambda event: (event.filed, event.accession), reverse=True)


def read_price_series(response: Response) -> dict[date, float]:
    """Parse the EIA daily workbook: sheet "Data 1", dates in column A, prices in column B."""
    try:
        book = xlrd.open_workbook(file_contents=response.content)
        sheet = book.sheet_by_name("Data 1")
    except (xlrd.XLRDError, ValueError, OSError) as exc:
        raise FetchError("EIA workbook could not be read") from exc
    result = {}
    for row in range(3, sheet.nrows):
        stamp, value = sheet.cell(row, 0), sheet.cell(row, 1)
        if stamp.ctype == xlrd.XL_CELL_DATE and value.ctype == xlrd.XL_CELL_NUMBER:
            day = xlrd.xldate_as_datetime(stamp.value, book.datemode).date()
            result[day] = float(value.value)
    if not result:
        raise FetchError("EIA workbook contains no daily observations")
    return result


def sdn_entities(raw: bytes) -> set[str]:
    """Index entity names only, without retaining personal or asset records."""
    names = set()
    # The legacy public export can terminate with the DOS end-of-file character.
    try:
        body = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        body = raw.decode("cp1252")
    records = csv.reader(StringIO(body.rstrip("\x1a\r\n")), strict=True)
    count = 0
    for row in records:
        if len(row) < 4 or not row[0].strip().isdigit() or not row[1].strip():
            raise FetchError("Unexpected OFAC SDN CSV record")
        count += 1
        if row[2].strip().lower() in {"entity", "-0-", ""}:
            names.add(name_key(row[1]))
    if not count or not names:
        raise FetchError("OFAC SDN entity list is empty")
    return names


@dataclass(frozen=True)
class Funding:
    """A complete period of net prime obligations by top-tier code."""

    amounts: dict[str, Decimal]
    sources: tuple[Source, ...]


class Providers:
    """Load upstream files or requests using the same analysis contracts."""

    def __init__(
        self,
        config: dict[str, Any],
        fixture_dir: Path,
        as_of: str,
        client: HttpClient | None,
    ) -> None:
        self.config = config
        self.fixture_dir = fixture_dir
        self.as_of = as_of
        self.client = client
        self.memo: dict[str, Any] = {}

    def _read(
        self,
        url: str,
        fixture: str,
        dataset: str,
        *,
        body: dict[str, Any] | None = None,
        cache: bool = True,
    ) -> tuple[Response, Source]:
        if self.client is not None:
            response = self.client.fetch(url, body, cache=cache)
            return response, public_source(dataset, url, response)
        relative = Path("tests/fixtures/snapshot") / fixture
        response = Response((self.fixture_dir / fixture).read_bytes(), self.as_of)
        return response, Source(
            dataset=f"Synthetic {dataset}", url=relative.as_posix(), retrieved_at=self.as_of
        )

    def _once(self, key: str, url: str, fixture: str, dataset: str) -> tuple[Any, Source]:
        if key not in self.memo:
            response, source = self._read(url, fixture, dataset)
            self.memo[key] = (response.json(), source)
        return self.memo[key]

    def cik(self, partner: Partner) -> str | None:
        """Use a verified CIK when supplied, or attempt one exact SEC identity match."""
        if partner.cik or not partner.is_filer:
            return partner.cik
        directory, _ = self._once(
            "tickers", self.config["sec"]["tickers"], "tickers.json", "SEC EDGAR ticker directory"
        )
        return find_cik(directory, partner.name)

    def companyfacts(self, cik: str) -> tuple[dict[str, Any], Source]:
        """Read consolidated facts for one resolved CIK."""
        url = self.config["sec"]["companyfacts"].format(cik=cik)
        response, source = self._read(url, f"companyfacts_{cik}.json", "SEC EDGAR companyfacts")
        payload = response.json()
        if str(payload["cik"]).zfill(10) != cik or not isinstance(payload["facts"], dict):
            raise FetchError("SEC companyfacts identifier or payload mismatch")
        return payload, source

    def filings(self, cik: str, asof: date, months: int) -> tuple[list[Event], list[Source]]:
        """Read the full requested window, following relevant official SEC archive blocks."""
        cfg = self.config["sec"]
        response, source = self._read(
            cfg["submissions"].format(cik=cik), f"submissions_{cik}.json", "SEC EDGAR submissions"
        )
        payload = response.json()
        if str(payload["cik"]).zfill(10) != cik:
            raise FetchError("SEC submissions identifier mismatch")
        filings = payload["filings"]
        pages = [(filings["recent"], source)]
        since = asof - relativedelta(months=months)
        for archive in filings["files"]:
            if date.fromisoformat(archive["filingTo"]) < since:
                continue
            if date.fromisoformat(archive["filingFrom"]) > asof:
                continue
            name = archive["name"]
            if not re.fullmatch(r"CIK[0-9]{10}-submissions-[0-9]+\.json", name):
                raise FetchError("Unexpected SEC archive path")
            page, archive_source = self._read(
                cfg["submissions_archive"].format(file=name), name, "SEC EDGAR submissions archive"
            )
            pages.append((page.json(), archive_source))
        return filing_events(pages, asof, months), [ref for _, ref in pages]

    def prices(self, series: str) -> tuple[dict[date, float], Source]:
        """Read one keyless EIA daily price download."""
        cfg = self.config["eia"][series]
        response, source = self._read(cfg["url"], f"eia_{series}.xls", "EIA daily spot prices")
        return read_price_series(response), source.model_copy(update={"note": cfg["series"]})

    def sanctions(self) -> tuple[set[str], Source]:
        """Read the OFAC primary SDN entity names without caching the raw list."""
        response, source = self._read(
            self.config["ofac"]["sdn"], "ofac_sdn.csv", "OFAC SDN primary-name list", cache=False
        )
        return sdn_entities(response.content), source

    def _federal_pages(
        self, key: str, body: dict[str, Any], filename: str, dataset: str
    ) -> tuple[list[dict[str, Any]], list[Source]]:
        cfg = self.config["usaspending"]
        rows: list[dict[str, Any]] = []
        sources = []
        for page in range(1, cfg["max_pages"] + 1):
            response, source = self._read(
                cfg[key],
                f"{filename}_{page}.json",
                dataset,
                body={**body, "page": page, "limit": cfg["page_size"]},
            )
            payload = response.json()
            result = payload["results"]
            next_page = payload["page_metadata"]["hasNext"]
            if not isinstance(result, list) or not isinstance(next_page, bool):
                raise FetchError("Invalid USAspending page")
            rows.extend(result)
            sources.append(source)
            if not next_page:
                return rows, sources
            if not result:
                raise FetchError("Empty intermediate USAspending page")
        raise FetchError("USAspending page limit reached; totals are incomplete")

    def recipient(
        self, partner: Partner, identity: Identity | None, slug: str
    ) -> tuple[str, str, list[Source]] | None:
        """Resolve a unique exact operating recipient; parent rollups are ineligible."""
        term = identity.uei if identity and identity.uei else partner.name
        rows, sources = self._federal_pages(
            "recipient",
            {"keyword": term, "award_type": "all"},
            f"recipient_{slug}",
            "USAspending recipient directory",
        )
        exact = [
            row
            for row in rows
            if row["uei"]
            and (
                row["uei"] == term
                if identity and identity.uei
                else name_key(row["name"]) == name_key(partner.name)
            )
        ]
        ueis = {row["uei"] for row in exact}
        if len(ueis) != 1:
            return None
        uei = next(iter(ueis))
        child = {
            row["id"] for row in exact if row["recipient_level"] == "C" and row["id"].endswith("-C")
        }
        if len(child) > 1 or not re.fullmatch(r"[0-9A-Z]{12}", uei):
            return None
        return (next(iter(child), ""), uei, sources)

    def funding(
        self, recipient: tuple[str, str, list[Source]], start: date, end: date, slug: str
    ) -> Funding:
        """Query one recipient and period, then decode funding agencies by stable ID."""
        cfg = self.config["usaspending"]
        agencies, reference = self._once(
            "agencies",
            cfg["toptier"],
            "toptier_agencies.json",
            "USAspending top-tier agency reference",
        )
        codes = {int(row["agency_id"]): row["toptier_code"] for row in agencies["results"]}
        if cfg["defense_code"] not in codes.values():
            raise FetchError("Configured defense code is missing from the reference")
        recipient_id, uei, directory_sources = recipient
        identity_filter = (
            {"recipient_id": recipient_id} if recipient_id else {"recipient_search_text": [uei]}
        )
        filters = {
            **identity_filter,
            "award_type_codes": cfg["award_types"],
            "time_period": [{"start_date": start.isoformat(), "end_date": end.isoformat()}],
        }
        rows, pages = self._federal_pages(
            "funding",
            {"filters": filters, "spending_level": "transactions"},
            f"funding_{slug}_{end}",
            "USAspending funding-agency obligations",
        )
        totals: dict[str, Decimal] = {}
        unlisted: list[str] = []
        for row in rows:
            try:
                amount = Decimal(str(row["amount"]))
            except (InvalidOperation, TypeError, ValueError, KeyError) as exc:
                raise FetchError(
                    f"Invalid USAspending obligation amount for agency id {row.get('id')!r}"
                ) from exc
            try:
                code = codes[int(row["id"])]
            except (TypeError, ValueError, KeyError):
                # The reference lists DoD, so an agency missing from it is federal funding
                # outside DoD: keep it under its own key and name it in the query note.
                code = f"agency id {row.get('id')}"
                unlisted.append(f"{row.get('name') or 'unnamed agency'} (id {row.get('id')})")
            if code in totals or not amount.is_finite():
                raise FetchError("Duplicate agency or invalid USAspending obligation amount")
            totals[code] = amount
        selection = f"Recipient {recipient_id or uei}, {start} to {end}; {len(pages)} API pages."
        if unlisted:
            selection += (
                " Counted outside DoD, not in the top-tier reference: "
                + "; ".join(sorted(unlisted))
                + "."
            )
        query = pages[-1].model_copy(update={"note": selection})
        return Funding(totals, (query, reference, *directory_sources))


def count_events(events: list[Event]) -> dict[str, int]:
    """Count accessions once for each applicable indicator."""
    counts = Counter(code for event in events for code in event.items)
    return {
        "late_filings": sum(event.form.startswith("NT ") for event in events),
        "non_reliance": counts["4.02"],
        "bankruptcy": counts["1.03"],
        "triggering_events": counts["2.04"],
        "cyber_filings": counts["1.05"],
        "ownership_filings": sum(
            bool({"2.01", "5.01"}.intersection(event.items)) for event in events
        ),
    }


def federal_years(asof: date, count: int) -> list[tuple[date, date]]:
    """Return the latest completed federal fiscal years, most recent first."""
    latest = asof.year if asof > date(asof.year, 9, 30) else asof.year - 1
    return [
        (date(year - 1, 10, 1), date(year, 10, 1) - timedelta(days=1))
        for year in range(latest, latest - count, -1)
    ]
