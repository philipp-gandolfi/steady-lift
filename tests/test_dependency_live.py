"""The live path of the Dependency Check, run against scripted providers instead of the network.

The providers answer with the same synthetic records the offline demo uses, so a live run
must reach the same ranking, values, bands and flags. Only provenance and timestamps differ.
"""

from __future__ import annotations

import csv
import io
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

import pytest

from steady_lift.cli import main
from steady_lift.core import http
from steady_lift.core.http import NetworkPolicyError
from steady_lift.dependency.api import load_sources

ROOT = Path(__file__).resolve().parents[1]
UA = "Synthetic Org synthetic@example.com"
ARGS = ["dependency", "--agency-subtier", "97AS", "--fiscal-year", "2025", "--top", "50"]


class Reply:
    def __init__(self, data: Any) -> None:
        self.content = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.status_code = 200
        self.headers: dict[str, str] = {}

    def iter_content(self, chunk_size: int = 1) -> Any:
        yield self.content

    def close(self) -> None:
        pass


class Providers:
    """USAspending, files.usaspending.gov and SEC EDGAR, answering from the demo records."""

    def __init__(self) -> None:
        self.settings = load_sources(ROOT / "config" / "sources.yaml")
        fixtures = ROOT / "tests" / "fixtures" / "dependency"
        self.tickers = json.loads((fixtures / "company_tickers.json").read_text())
        self.submissions = json.loads((fixtures / "submissions.json").read_text())
        self.facts = json.loads((fixtures / "companyfacts.json").read_text())
        with (ROOT / "data/synthetic/synthetic_dependency_actions.csv").open(newline="") as f:
            reader = csv.DictReader(f)
            self.fields = reader.fieldnames
            self.rows = list(reader)
        self.archives: dict[str, list[dict[str, str]]] = {}
        self.calls: list[tuple[str, str]] = []

    def _zip(self, rows: list[dict[str, str]]) -> bytes:
        text = io.StringIO()
        writer = csv.DictWriter(text, fieldnames=self.fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
        buffer = io.BytesIO()
        with ZipFile(buffer, "w") as archive:
            archive.writestr("Contracts_PrimeTransactions_1.csv", text.getvalue())
        return buffer.getvalue()

    def request(self, method: str, url: str, **kwargs: Any) -> Reply:
        self.calls.append((method, url))
        ends = self.settings.endpoints
        folder = ends["award_files"]
        if url == ends["agency_codes"]:
            return Reply(
                b"AGENCY NAME,SUBTIER CODE,SUBTIER NAME\n"
                b"Department of Defense,97AS,Defense Logistics Agency\n"
            )
        if url == ends["award_submit"]:
            window = kwargs["json"]["filters"]["date_range"]
            name = f"PrimeTransactions_{window['start_date']}.zip"
            self.archives[name] = [
                row
                for row in self.rows
                if window["start_date"] <= row["action_date"] <= window["end_date"]
            ]
            return Reply({"file_name": name, "file_url": folder + name})
        if url.startswith(ends["award_status"]):
            name = parse_qs(urlsplit(url).query)["file_name"][0]
            rows = len(self.archives[name])
            return Reply({"status": "finished", "total_rows": rows, "file_url": folder + name})
        if url.startswith(folder):
            return Reply(self._zip(self.archives[url.removeprefix(folder)]))
        assert kwargs["headers"]["User-Agent"] == UA
        if url == ends["sec_tickers"]:
            return Reply(self.tickers)
        cik = re.search(r"CIK(\d{10})\.json$", url)
        assert cik, url
        table = self.submissions if "/submissions/" in url else self.facts
        return Reply(table[cik.group(1)])

    def close(self) -> None:
        pass


@pytest.fixture
def providers(monkeypatch: pytest.MonkeyPatch) -> Providers:
    scripted = Providers()
    original = http.HttpClient

    def client(**kwargs: Any) -> http.HttpClient:
        moments = [0.0]

        def sleep(seconds: float) -> None:
            moments[0] += seconds

        return original(session=scripted, sleep=sleep, clock=lambda: moments[0], **kwargs)

    monkeypatch.setattr(http, "HttpClient", client)
    monkeypatch.setenv("SL_USER_AGENT", UA)
    return scripted


def _comparable(findings: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    rows = []
    for item in findings:
        rows.append(
            (
                item["rank"],
                item["group_key"],
                item["entity"]["name"],
                item["entity"]["cik"],
                item["match"]["method"],
                tuple(item["flags"]),
                tuple(item["review_reasons"]),
                tuple((i["key"], i["value"], i["band"]) for i in item["indicators"]),
            )
        )
    return rows


def test_live_run_matches_the_offline_demo(tmp_path: Path, providers: Providers) -> None:
    live, offline = tmp_path / "live", tmp_path / "offline"
    overrides = ROOT / "data/synthetic/synthetic_dependency_overrides.csv"
    cache = tmp_path / "cache"
    live_args = ["--out", str(live), "--cache-dir", str(cache), "--overrides", str(overrides)]
    assert main([*ARGS, *live_args]) == 0
    assert main([*ARGS, "--out", str(offline), "--offline"]) == 0

    got = json.loads((live / "findings.json").read_text())
    want = json.loads((offline / "findings.json").read_text())
    assert got["mode"] == "live" and want["mode"] == "offline"
    assert _comparable(got["findings"]) == _comparable(want["findings"])
    assert got["review_queue"] == want["review_queue"]

    # Twelve monthly slices for the fiscal year; every provider host is on the allowlist.
    submits = [url for method, url in providers.calls if method == "POST"]
    assert len(submits) == 12
    hosts = {urlsplit(url).hostname for _, url in providers.calls}
    assert hosts == {"files.usaspending.gov", "api.usaspending.gov", "data.sec.gov", "www.sec.gov"}

    # Live provenance points at the public sources, never at fixture files.
    sources = [s for item in got["findings"] for i in item["indicators"] for s in i["sources"]]
    assert all(s["url"].startswith("https://") for s in sources)
    assert not any("tests/fixtures" in (s["note"] or "") for s in sources)
    assert any(s["url"].startswith("https://www.sec.gov/Archives/edgar/data/") for s in sources)

    # A second run within the cache lifetimes is served entirely from the disk cache.
    before = len(providers.calls)
    assert main([*ARGS, *live_args]) == 0
    assert providers.calls[before:] == []


def test_every_configured_endpoint_is_reachable_only_through_the_allowlist(tmp_path: Path) -> None:
    settings = load_sources(ROOT / "config" / "sources.yaml")
    client = http.HttpClient(root=ROOT, cache_dir=tmp_path)
    per_host: dict[str, list[str]] = defaultdict(list)
    for name, template in settings.endpoints.items():
        url = template.format(cik="0000000001", accession="000000000125000001", filename="a.htm")
        if name == "sec_filing":
            # Filing locators are evidence links for readers; the code never downloads them.
            with pytest.raises(NetworkPolicyError):
                client.cached(url)
            continue
        source, _ = client._source_for(url)
        per_host[source].append(name)
    assert dict(per_host) == {
        "usaspending_files": ["agency_codes", "award_files"],
        "usaspending": ["award_submit", "award_status"],
        "sec_edgar": ["sec_tickers", "sec_submissions", "sec_facts"],
    }
