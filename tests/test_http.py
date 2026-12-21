"""Network policy: allowlist on every hop, User-Agent, retries, limits, cache and offline replay."""

from __future__ import annotations

import socket
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
import requests
import yaml

from steady_lift.core.http import (
    FetchError,
    HttpClient,
    NetworkPolicyError,
    OfflineFixtureMissing,
    Response,
    SourceRequestError,
    request_key,
)

SEC = "https://data.sec.gov/submissions/CIK0000000001.json"
USA = "https://api.usaspending.gov/api/v2/references/toptier_agencies/"
EIA = "https://www.eia.gov/dnav/pet/hist_xls/RBRTEd.xls"
OFAC = "https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/SDN.CSV"
S3 = "https://wc2h-sls-prod-public-published.s3.us-gov-west-1.amazonaws.com/SDN.CSV?X-Amz-Signature=secret"
UA = "Example Org research contact@example.com"


class FakeResponse:
    def __init__(self, status: int = 200, body: bytes = b"{}", headers: dict | None = None) -> None:
        self.status_code = status
        self.content = body
        self.headers = headers or {}
        self.closed = False

    def iter_content(self, chunk_size: int = 1) -> Any:
        for i in range(0, len(self.content), chunk_size):
            yield self.content[i : i + chunk_size]

    def close(self) -> None:
        self.closed = True


class FakeSession:
    def __init__(self, answers: list) -> None:
        self.answers = list(answers)
        self.calls: list[dict[str, Any]] = []

    def request(self, method: str, url: str, **kwargs: Any) -> FakeResponse:
        self.calls.append({"method": method, "url": url, **kwargs})
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def close(self) -> None:
        pass


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def make(root: Path, answers: list, **kwargs: Any):
    session, clk = FakeSession(answers), FakeClock()
    client = HttpClient(root=root, session=session, sleep=clk.sleep, clock=clk.clock, **kwargs)
    return client, session, clk


def test_unlisted_host_is_refused_before_any_request(tmp_root: Path) -> None:
    client, session, _ = make(tmp_root, [])
    with pytest.raises(NetworkPolicyError, match="not listed"):
        client.fetch("https://example.com/data.json")
    assert session.calls == []


@pytest.mark.parametrize(
    "url",
    [
        "http://api.usaspending.gov/api/v2/",
        "https://user:pw@api.usaspending.gov/api/v2/",
        "https://api.usaspending.gov:8443/api/v2/",
    ],
)
def test_only_plain_https_is_allowed(tmp_root: Path, url: str) -> None:
    client, _, _ = make(tmp_root, [])
    with pytest.raises(NetworkPolicyError):
        client.fetch(url)


def test_path_prefix_is_enforced_where_configured(tmp_root: Path) -> None:
    client, session, _ = make(tmp_root, [FakeResponse(body=b"xls")])
    with pytest.raises(NetworkPolicyError, match="path"):
        client.fetch("https://www.eia.gov/other/page.htm")
    assert client.fetch(EIA).content == b"xls"
    assert len(session.calls) == 1


def test_redirect_hops_are_checked_and_signed_urls_stay_private(tmp_root: Path) -> None:
    client, session, _ = make(
        tmp_root, [FakeResponse(302, b"", {"Location": S3}), FakeResponse(body=b"1,ENTITY")]
    )
    got = client.fetch(OFAC)
    assert got.content == b"1,ENTITY"
    assert got.url == OFAC
    assert [urlsplit(c["url"]).hostname for c in session.calls] == [
        "sanctionslistservice.ofac.treas.gov",
        "wc2h-sls-prod-public-published.s3.us-gov-west-1.amazonaws.com",
    ]
    assert all(c["allow_redirects"] is False for c in session.calls)
    assert all("secret" not in p.read_text() for p in client.cache_dir.glob("*.meta.json"))


def test_redirect_to_unlisted_host_is_refused(tmp_root: Path) -> None:
    client, session, _ = make(
        tmp_root, [FakeResponse(302, b"", {"Location": "https://unapproved.invalid/x"})]
    )
    with pytest.raises(NetworkPolicyError, match="not listed"):
        client.fetch(OFAC)
    assert len(session.calls) == 1


def test_post_redirect_and_endless_redirects_are_refused(tmp_root: Path) -> None:
    client, _, _ = make(tmp_root, [FakeResponse(307, b"", {"Location": USA})])
    with pytest.raises(SourceRequestError, match="unexpected redirect"):
        client.fetch(USA, {"filters": {}})
    loop = [FakeResponse(302, b"", {"Location": USA}) for _ in range(4)]
    client, _, _ = make(tmp_root, loop, redirect_limit=3)
    with pytest.raises(SourceRequestError, match="too many redirects"):
        client.fetch(USA, cache=False)


def test_all_requests_go_to_listed_hosts(tmp_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Mock the network and assert the host names (engineering standard, section 7)."""
    monkeypatch.setenv("SL_USER_AGENT", UA)
    urls = [SEC, USA, EIA, OFAC]
    client, session, _ = make(tmp_root, [FakeResponse() for _ in urls], use_cache=False)
    for url in urls:
        client.fetch(url)
    hosts = {urlsplit(call["url"]).hostname for call in session.calls}
    assert hosts <= set(client.allowed_hosts)


def test_sec_requires_a_declared_user_agent_with_contact(
    tmp_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, session, _ = make(tmp_root, [FakeResponse()])
    for value in ("", "Example Org research"):
        monkeypatch.setenv("SL_USER_AGENT", value)
        with pytest.raises(NetworkPolicyError, match="SL_USER_AGENT"):
            client.fetch(SEC)
    assert session.calls == []
    monkeypatch.setenv("SL_USER_AGENT", UA)
    assert client.fetch(SEC).json() == {}
    assert session.calls[0]["headers"]["User-Agent"] == UA


def test_other_sources_get_the_product_user_agent(tmp_root: Path) -> None:
    client, session, _ = make(tmp_root, [FakeResponse()])
    client.fetch(USA)
    assert session.calls[0]["headers"]["User-Agent"].startswith("steady-lift/")


def test_retries_honor_retry_after_seconds_and_dates(tmp_root: Path) -> None:
    later = format_datetime(datetime.now(UTC) + timedelta(seconds=30), usegmt=True)
    client, session, clk = make(
        tmp_root,
        [
            FakeResponse(429, b"", {"Retry-After": "3"}),
            FakeResponse(503, b"", {"Retry-After": later}),
            FakeResponse(503),
            FakeResponse(body=b'{"ok": true}'),
        ],
    )
    assert client.fetch(USA).json() == {"ok": True}
    assert len(session.calls) == 4
    assert clk.sleeps[0] == 3.0
    assert 25 <= clk.sleeps[1] <= 30
    assert clk.sleeps[2] == 4.0


def test_gives_up_after_the_last_retry_or_an_overlong_wait(tmp_root: Path) -> None:
    client, _, _ = make(tmp_root, [FakeResponse(500)] * 3, max_retries=2)
    with pytest.raises(SourceRequestError, match="after 3 attempts"):
        client.fetch(USA)
    client, session, _ = make(tmp_root, [FakeResponse(429, b"", {"Retry-After": "9999"})])
    with pytest.raises(SourceRequestError, match="after 1 attempts"):
        client.fetch(USA)
    assert len(session.calls) == 1


def test_client_errors_are_not_retried(tmp_root: Path) -> None:
    client, session, _ = make(tmp_root, [FakeResponse(404)])
    with pytest.raises(SourceRequestError, match="HTTP 404"):
        client.fetch(USA)
    assert len(session.calls) == 1


def test_connection_errors_are_retried(tmp_root: Path) -> None:
    client, _, _ = make(tmp_root, [requests.ConnectionError("reset"), FakeResponse(body=b"[1]")])
    assert client.fetch(USA).json() == [1]


def test_rate_limit_spaces_requests_per_source(
    tmp_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SL_USER_AGENT", UA)
    client, _, clk = make(tmp_root, [FakeResponse(), FakeResponse()], use_cache=False)
    client.fetch(SEC)
    client.fetch("https://www.sec.gov/files/company_tickers.json")
    assert clk.sleeps == [pytest.approx(0.2)]


def test_cache_serves_repeat_requests_and_can_be_bypassed(tmp_root: Path) -> None:
    client, session, _ = make(
        tmp_root, [FakeResponse(body=b'{"n": 1}'), FakeResponse(body=b'{"n": 2}')]
    )
    first = client.fetch(USA, params={"page": 1})
    second = client.fetch(USA, params={"page": 1})
    assert len(session.calls) == 1
    assert second.from_cache and second.content == first.content
    assert second.url == f"{USA}?page=1"
    assert client.cached(USA, params={"page": 1}) is not None
    client.invalidate(USA, params={"page": 1})
    assert client.fetch(USA, params={"page": 1}, ttl_seconds=0).json() == {"n": 2}


def test_size_limit_is_enforced(tmp_root: Path) -> None:
    client, _, _ = make(tmp_root, [FakeResponse(body=b"x" * 2048)])
    with pytest.raises(SourceRequestError, match="exceeds"):
        client.download(USA, max_bytes=1024)
    assert not list(client.cache_dir.glob("*.body"))


def test_download_streams_to_the_cache(tmp_root: Path) -> None:
    client, session, _ = make(tmp_root, [FakeResponse(body=b"zip-bytes")])
    first = client.download(EIA)
    assert first.path.read_bytes() == b"zip-bytes"
    second = client.download(EIA)
    assert second.from_cache and second.path == first.path
    assert len(session.calls) == 1


def test_api_key_is_sent_but_never_stored(tmp_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = yaml.safe_load((tmp_root / "config" / "sources.yaml").read_text())
    config["sources"]["keyed"] = {
        "hosts": ["api.example.org"],
        "api_key_env": "TEST_KEY",
        "api_key_param": "api_key",
    }
    (tmp_root / "config" / "sources.yaml").write_text(yaml.safe_dump(config))
    monkeypatch.setenv("TEST_KEY", "secret-key-123")
    client, session, _ = make(tmp_root, [FakeResponse()], record_fixtures=True)
    got = client.fetch("https://api.example.org/v2/data", params={"frequency": "daily"})
    assert session.calls[0]["params"]["api_key"] == "secret-key-123"
    assert "secret-key-123" not in got.url
    stored = [p for p in tmp_root.rglob("*") if p.is_file() and ".meta.json" in p.name]
    assert len(stored) == 2
    assert all("secret-key-123" not in p.read_text() for p in stored)


def test_offline_replays_a_recorded_response(tmp_root: Path) -> None:
    client, _, _ = make(
        tmp_root, [FakeResponse(body=b'{"rows": [1, 2]}')], record_fixtures=True, use_cache=False
    )
    live = client.fetch(USA, params={"fy": 2025})
    offline = HttpClient(root=tmp_root, offline=True).fetch(USA, params={"fy": 2025})
    assert (offline.content, offline.retrieved_at, offline.url) == (
        live.content,
        live.retrieved_at,
        live.url,
    )
    assert HttpClient(root=tmp_root, offline=True).download(USA, params={"fy": 2025}).path.is_file()


def test_offline_never_opens_the_network(tmp_root: Path) -> None:
    session = FakeSession([])
    client = HttpClient(root=tmp_root, offline=True, session=session)
    with pytest.raises(OfflineFixtureMissing, match="tests/fixtures/http/"):
        client.fetch(USA)
    with pytest.raises(NetworkPolicyError):
        client.fetch("https://example.com/")
    assert session.calls == []
    assert issubclass(OfflineFixtureMissing, FetchError)


def test_get_helpers_decode(tmp_root: Path) -> None:
    client, _, _ = make(
        tmp_root,
        [FakeResponse(body=b'{"a": 1}'), FakeResponse(body=b"a,b"), FakeResponse(body=b"{}")],
        use_cache=False,
    )
    assert client.get_json(USA).data == {"a": 1}
    assert client.get_text(OFAC).data == "a,b"
    assert client.post_json(USA, {"x": 1}).data == {}
    with pytest.raises(FetchError, match="valid JSON"):
        Response(b"<html>maintenance</html>", "2026-12-04T00:00:00Z").json()


def test_request_key_ignores_parameter_order() -> None:
    assert request_key("get", USA, {"b": 1, "a": 2}) == request_key("GET", USA, {"a": 2, "b": 1})


def test_tests_cannot_reach_the_network() -> None:
    with pytest.raises(RuntimeError, match="disabled"):
        socket.create_connection(("example.com", 443))
