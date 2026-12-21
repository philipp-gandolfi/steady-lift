"""Dependency Check acquisition through the shared client, with a scripted provider."""

from __future__ import annotations

import io
import json
from datetime import date
from typing import Any
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

import pytest

from steady_lift.core.http import FetchError, HttpClient, NetworkPolicyError
from steady_lift.dependency.api import AWARD_FIELDS, SECAPI, AwardsAPI, fetch_json, resolve_agency
from steady_lift.dependency.awards import read_actions

UA = "Synthetic Org synthetic@example.com"


class Reply:
    """Minimal streamed response."""

    def __init__(self, data: Any, status: int = 200, headers: dict | None = None) -> None:
        self.content = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.status_code = status
        self.headers = headers or {}

    def iter_content(self, chunk_size: int = 1) -> Any:
        yield self.content

    def close(self) -> None:
        pass


class Provider:
    """Answers by URL, the way USAspending, files.usaspending.gov and EDGAR would."""

    def __init__(self, routes) -> None:
        self.routes = routes
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def request(self, method: str, url: str, **kwargs: Any) -> Reply:
        self.calls.append((method, url, kwargs))
        return self.routes(method, url, kwargs)

    def close(self) -> None:
        pass


class Clock:
    """Time that moves only when the client sleeps."""

    def __init__(self, sleeps: list[float] | None) -> None:
        self.now = 0.0
        self.sleeps = sleeps if sleeps is not None else []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def client_for(root, tmp_path, provider, sleeps=None) -> HttpClient:
    clock = Clock(sleeps)
    return HttpClient(
        root=root,
        session=provider,
        cache_dir=tmp_path / "cache",
        sleep=clock.sleep,
        clock=clock.clock,
    )


def archive_bytes() -> bytes:
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as archive:
        archive.writestr("PrimeTransactions.csv", ",".join(AWARD_FIELDS) + "\n")
    return buffer.getvalue()


def test_agency_archive_and_edgar_flow_uses_allowlist_and_cache(
    root, tmp_path, settings, monkeypatch
):
    monkeypatch.setenv("SL_USER_AGENT", UA)
    folder = settings.endpoints["award_files"]
    name = "synthetic_archive.zip"
    payload = archive_bytes()

    def routes(method, url, kwargs):
        assert kwargs["allow_redirects"] is False
        if url == settings.endpoints["agency_codes"]:
            return Reply(
                b"AGENCY NAME,SUBTIER CODE,SUBTIER NAME\n"
                b"Department of Defense,97AS,Defense Logistics Agency\n"
            )
        if url == settings.endpoints["award_submit"]:
            assert method == "POST"
            query = kwargs["json"]
            assert query["filters"]["agencies"][0]["type"] == "funding"
            assert query["filters"]["agencies"][0]["name"] == "Defense Logistics Agency"
            assert query["filters"]["prime_award_types"] == ["A", "B", "C", "D"]
            assert "type_of_contract_pricing" in query["columns"]
            return Reply({"file_name": name, "file_url": folder + name})
        if url.startswith(settings.endpoints["award_status"]):
            return Reply({"status": "finished", "total_rows": 0, "file_url": folder + name})
        if url == folder + name:
            return Reply(payload)
        assert urlsplit(url).hostname in {"data.sec.gov", "www.sec.gov"}
        assert kwargs["headers"]["User-Agent"] == UA
        return Reply({"cik": 1})

    provider = Provider(routes)
    with client_for(root, tmp_path, provider) as client:
        agency = resolve_agency(client, settings, "97AS")
        assert (agency.name, agency.toptier) == (
            "Defense Logistics Agency",
            "Department of Defense",
        )
        day = date(2025, 6, 1)
        api = AwardsAPI(client, settings)
        first = api.archive(agency, day, day)
        assert list(read_actions(first, "97AS")) == []
        assert first.expected_rows == 0
        second = api.archive(agency, day, day)
        assert second.path == first.path
        assert second.source.retrieved_at == first.source.retrieved_at
        edgar = SECAPI(client, settings)
        assert edgar.load("submissions", "0000000001")[0] == {"cik": 1}
        edgar.load("submissions", "0000000001")
        edgar.load("tickers")
        for forbidden in (
            "https://other.example/demo",
            "https://api.usaspending.gov/unknown",
            "https://files.usaspending.gov/private/agency_codes.csv",
            "http://api.usaspending.gov/api/v2/download/status",
        ):
            with pytest.raises(NetworkPolicyError):
                client.fetch(forbidden)
    hosts = {urlsplit(url).hostname for _, url, _ in provider.calls}
    assert hosts == {"files.usaspending.gov", "api.usaspending.gov", "data.sec.gov", "www.sec.gov"}
    assert sum(url == folder + name for _, url, _ in provider.calls) == 1
    assert sum(url == settings.endpoints["award_submit"] for _, url, _ in provider.calls) == 1
    assert sum("submissions" in url for _, url, _ in provider.calls) == 1


def test_live_run_requests_every_slice_before_waiting(monkeypatch, settings):
    from steady_lift.dependency import pipeline

    calls: list[tuple[str, date]] = []
    agency = type("A", (), {"name": "Defense Logistics Agency", "toptier": "x", "code": "97AS"})
    monkeypatch.setattr(pipeline, "resolve_agency", lambda *args: agency)
    monkeypatch.setattr(
        AwardsAPI, "request", lambda self, a, first, last: calls.append(("request", first)) or first
    )
    monkeypatch.setattr(
        AwardsAPI, "collect_all", lambda self, jobs: calls.append(("collect", len(jobs))) or jobs
    )
    run = pipeline.prepare_live(settings, None, "97AS", 2025, 50)
    assert [kind for kind, _ in calls] == ["request"] * 12 + ["collect"]
    assert calls[-1] == ("collect", 12)
    assert len(run.archives) == 12


def test_unfinished_archives_are_reported_together(root, tmp_path, settings):
    folder = settings.endpoints["award_files"]
    payload = archive_bytes()

    def routes(method, url, kwargs):
        if url == settings.endpoints["award_submit"]:
            name = "job_" + kwargs["json"]["filters"]["date_range"]["start_date"] + ".zip"
            return Reply({"file_name": name, "file_url": folder + name})
        if url.startswith(settings.endpoints["award_status"]):
            name = parse_qs(urlsplit(url).query)["file_name"][0]
            if "2025-06" in name:
                return Reply({"status": "finished", "total_rows": 0, "file_url": folder + name})
            return Reply({"status": "running", "total_rows": 0, "seconds_elapsed": 60})
        if url.startswith(folder):
            return Reply(payload)
        raise AssertionError(url)

    provider = Provider(routes)
    agency = type("A", (), {"name": "Defense Logistics Agency", "toptier": "x", "code": "97AS"})
    with client_for(root, tmp_path, provider) as client:
        api = AwardsAPI(client, settings)
        jobs = [
            api.request(agency, date(2025, 6, 1), date(2025, 6, 30)),
            api.request(agency, date(2025, 7, 1), date(2025, 7, 31)),
        ]
        with pytest.raises(FetchError, match="still building 1 of 2 archives"):
            api.collect_all(jobs)
    downloads = [url for _, url, _ in provider.calls if url.startswith(folder)]
    assert downloads == [folder + "job_2025-06-01.zip"]


def test_unexpected_archive_location_is_refused_and_forgotten(root, tmp_path, settings):
    def routes(method, url, kwargs):
        if url == settings.endpoints["award_submit"]:
            return Reply({"file_name": "a.zip", "file_url": "https://files.usaspending.gov/b.zip"})
        raise AssertionError(url)

    provider = Provider(routes)
    agency = type("A", (), {"name": "Defense Logistics Agency", "toptier": "x", "code": "97AS"})
    with client_for(root, tmp_path, provider) as client:
        api = AwardsAPI(client, settings)
        for _ in range(2):
            with pytest.raises(FetchError, match="unexpected archive location"):
                api.archive(agency, date(2025, 6, 1), date(2025, 6, 30))
    # The bad job answer was not kept: the second attempt asked the provider again.
    assert len(provider.calls) == 2


def test_a_transfer_that_runs_too_long_is_stopped(root, tmp_path, settings):
    ticks = iter(range(0, 10**9, 1000))
    provider = Provider(lambda method, url, kwargs: Reply(b"slow"))
    client = HttpClient(
        root=root,
        session=provider,
        cache_dir=tmp_path / "cache",
        sleep=lambda seconds: None,
        clock=lambda: float(next(ticks)),
    )
    with client, pytest.raises(FetchError, match="longer than 900 seconds"):
        client.download(settings.endpoints["agency_codes"], ttl_seconds=60)
    assert len(provider.calls) == 1


def test_provider_errors_are_retried_then_cached(root, tmp_path, settings):
    url = settings.endpoints["agency_codes"]
    answers = [Reply(b"", 429, {"Retry-After": "1"}), Reply(b"", 503), Reply(b"ok")]
    provider = Provider(lambda method, address, kwargs: answers.pop(0))
    sleeps: list[float] = []
    with client_for(root, tmp_path, provider, sleeps) as client:
        assert client.download(url, ttl_seconds=60).path.read_bytes() == b"ok"
        assert client.download(url, ttl_seconds=60).path.read_bytes() == b"ok"
    assert sleeps == [1.0, 2.0]
    assert len(provider.calls) == 3


def test_json_must_be_an_object(root, tmp_path, settings, monkeypatch):
    monkeypatch.setenv("SL_USER_AGENT", UA)
    url = settings.endpoints["sec_tickers"]
    provider = Provider(lambda method, address, kwargs: Reply([1, 2, 3]))
    with client_for(root, tmp_path, provider) as client:
        with pytest.raises(FetchError, match="JSON object"):
            fetch_json(client, url, ttl=60)
        assert client.cached(url, ttl_seconds=60) is None


def test_offline_client_never_reaches_providers(root, tmp_path, settings):
    provider = Provider(lambda *args: pytest.fail("offline client contacted a provider"))
    client = HttpClient(root=root, offline=True, session=provider, cache_dir=tmp_path)
    with pytest.raises(FetchError):
        client.download(settings.endpoints["agency_codes"], ttl_seconds=60)
    assert client.cached(settings.endpoints["agency_codes"], ttl_seconds=60) is None
