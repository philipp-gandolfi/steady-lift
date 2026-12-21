"""Offline acceptance tests for the public snapshot module."""

import csv
import json
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import requests
import yaml

from steady_lift.cli import main
from steady_lift.core.bands import assign_band, load_thresholds
from steady_lift.core.http import FetchError, HttpClient
from steady_lift.core.provenance import Source
from steady_lift.snapshot.models import Observed, Partner, Portfolio
from steady_lift.snapshot.pipeline import read_rows
from steady_lift.snapshot.providers import Funding, Providers, find_cik, sdn_entities
from steady_lift.snapshot.scoring import (
    funding_observations,
    market_observations,
    statement_observations,
)
from steady_lift.snapshot.xbrl import CompanyFacts, Statement

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures/snapshot"
RULES = load_thresholds(ROOT / "config/thresholds.yaml", "snapshot")
CONFIG = yaml.safe_load((ROOT / "config/sources.yaml").read_text())["snapshot"]
REF = Source(dataset="Synthetic test", url="tests/fixtures", retrieved_at="2026-12-04T12:00:00Z")


def fixtures(name: str) -> dict[str, Any]:
    """Read a synthetic fixture payload."""
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_cli_offline_deterministic(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Require the normal CLI to render all outputs without an HTTP request."""

    def fail(*args: Any, **kwargs: Any) -> None:
        pytest.fail("offline execution attempted network access")

    monkeypatch.setattr(requests.Session, "request", fail)
    monkeypatch.chdir(ROOT)
    out = tmp_path / "snapshot"
    args = [
        "snapshot",
        "--universe",
        str(tmp_path / "unavailable.csv"),
        "--offline",
        "--out",
        str(out),
    ]
    assert main(args) == 0
    first = {p.relative_to(out): p.read_bytes() for p in out.rglob("*") if p.is_file()}
    assert main(args) == 0
    assert first == {p.relative_to(out): p.read_bytes() for p in out.rglob("*") if p.is_file()}
    assert {
        Path(name) for name in ("index.html", "findings.json", "findings.csv", "method.html")
    } <= (first.keys())
    payload = Portfolio.model_validate_json(first[Path("findings.json")])
    assert payload.schema_version == "1.0"
    assert payload.mode == "offline"
    assert len(payload.findings) == 5
    assert b"NaN" not in first[Path("findings.json")]
    assert b"Infinity" not in first[Path("findings.json")]
    assert b"Independent prototype by Gandolfi Insight" in first[Path("index.html")]
    assert (
        b"Changes since prior run" in first[Path("partners/example-regional-air-freight-inc.html")]
    )
    cyber = next(finding for finding in payload.findings if "Regional" in finding.entity.name)
    assert "new_cyber_filing" in cyber.flags
    assert any(change.sources for change in cyber.changes)
    harbor = next(finding for finding in payload.findings if "Harbor" in finding.entity.name)
    assert {"distress_zone", "multiple_red_bands", "short_cash_runway"} <= set(harbor.flags)
    late = next(item for item in harbor.indicators if item.key == "late_filings")
    assert late.value == 2
    assert any("archive" in source.dataset for source in late.sources)
    private = next(
        finding for finding in payload.findings if finding.entity.filer_type == "private"
    )
    assert private.coverage < 0.25
    assert {item.key for item in private.indicators if item.value is not None} == {
        "entity_sdn",
        "parent_sdn",
        "defense_obligations",
        "federal_concentration",
    }
    assert next(item for item in private.indicators if item.key == "parent_sdn").value == 1
    assert private.parent_country == "US"
    for finding in payload.findings:
        assert all(item.sources for item in [*finding.indicators, *finding.history])
        observed = sum(item.value is not None for item in finding.indicators)
        assert finding.coverage == pytest.approx(observed / len(finding.indicators))
        for item in [*finding.indicators, *finding.history]:
            assert item.band == assign_band(item.value, RULES["bands"].get(item.key))
        expected = [f"partners/{finding.slug}.{ext}" for ext in ("html", "json", "csv")]
        assert {Path(path) for path in expected} <= first.keys()
    with (out / "findings.csv").open(newline="", encoding="utf-8") as file:
        assert {row["series"] for row in csv.DictReader(file)} == {"current", "history"}


def test_annual_comparable_ttm_and_no_lookahead() -> None:
    """Compute only qualified statements and ignore facts filed after the run."""
    payload = fixtures("companyfacts_9999900001.json")
    raw = payload["facts"]["us-gaap"]["Assets"]["units"]["USD"]
    raw.extend(
        [
            {**raw[-1], "filed": "2027-01-02", "val": 1},
            {**raw[-1], "filed": "bad date", "val": 1},
            {**raw[-1], "filed": "2026-11-28", "val": "NaN"},
        ]
    )
    mapper = CompanyFacts(payload, REF, date(2026, 12, 4), "sec_10k", "air", RULES["parameters"])
    annual = mapper.annual()
    assert len(annual) == 4
    assert annual[0].end == date(2025, 12, 31)
    assert annual[0].values["assets"].value > 1
    ttm = mapper.ttm(annual)
    assert ttm is not None
    assert ttm.label == "TTM to 2026-09-30"
    assert ttm.values["assets"].value > 1
    assert len(ttm.values["revenue"].sources) == 3
    assert ttm.values["revenue"].value == pytest.approx(413_540_000)
    assert mapper.ttm([]) is None
    ifrs = CompanyFacts(
        fixtures("companyfacts_9999900004.json"),
        REF,
        date(2026, 12, 4),
        "sec_20f",
        "sea",
        RULES["parameters"],
    )
    assert ifrs.annual()[0].currency == "EUR"
    assert ifrs.ttm(ifrs.annual()) is None


@pytest.mark.parametrize(
    ("value", "band"), [(1.099, "red"), (1.10, "amber"), (2.60, "amber"), (2.601, "green")]
)
def test_altman_boundaries(value: float, band: str) -> None:
    """Use the configured open and closed boundaries exactly."""
    assert assign_band(value, RULES["bands"]["altman_z"]) == band


def _fiscal_year(**values: float) -> Statement:
    observed = {key: Observed(value, (REF,)) for key, value in values.items()}
    return Statement(date(2025, 1, 1), date(2025, 12, 31), "FY ending 2025-12-31", "USD", observed)


@pytest.mark.parametrize(
    ("extra", "total_liabilities"),
    [
        ({"liabilities": 550.0, "parent_equity": 400.0}, 550.0),
        ({"total_equity": 400.0, "parent_equity": 380.0}, 600.0),
        ({"parent_equity": 400.0}, 600.0),
        ({"parent_equity": 380.0, "noncontrolling_interest": 20.0}, 600.0),
    ],
)
def test_altman_total_liabilities_fallbacks(
    extra: dict[str, float], total_liabilities: float
) -> None:
    """Derive total liabilities when a filer tags only the parent's equity."""
    base = {
        "assets": 1_000.0,
        "current_assets": 300.0,
        "current_liabilities": 200.0,
        "retained": 150.0,
        "operating_income": 80.0,
        "revenue": 900.0,
        "equity": 400.0,
    }
    parameters = RULES["parameters"]
    weights = parameters["altman_coefficients"]["value"]
    parts = (100 / 1_000, 150 / 1_000, 80 / 1_000, 400 / total_liabilities)
    result = statement_observations(_fiscal_year(**base, **extra), None, parameters, REF)
    assert result["altman_z"] is not None
    assert result["altman_z"].value == pytest.approx(
        sum(w * p for w, p in zip(weights, parts, strict=True))
    )
    assert statement_observations(_fiscal_year(**base), None, parameters, REF)["altman_z"] is None


def test_agency_deobligations_and_market_window() -> None:
    """Preserve signed funding and avoid overstating the concentration proxy."""
    funding = Funding({"097": Decimal(-5), "001": Decimal(15), "002": Decimal(5)}, (REF,))
    ratios = funding_observations(funding, "097", Observed(20, (REF,)))
    assert ratios["defense_obligations"].value == -5
    assert ratios["defense_share"].value == -25
    assert ratios["federal_concentration"].value == 75
    empty = funding_observations(Funding({}, (REF,)), "097")
    assert empty["defense_obligations"].value == 0
    assert empty["federal_concentration"] is None
    assert market_observations({}, date(2026, 12, 4), REF, RULES["parameters"]) == (None, {})
    day = date(2026, 12, 4)
    values = {day - timedelta(days=i): 10.0 for i in range(1, 400)}
    values[day] = 12.0
    values[day + timedelta(days=1)] = 99.0
    observed, market = market_observations(values, day, REF, RULES["parameters"])
    assert observed == day.isoformat()
    assert market["mean"].value == 10
    assert market["deviation"].value == pytest.approx(20)
    small = {day: 5.2, day - timedelta(days=1): float("nan")}
    assert set(market_observations(small, day, REF, RULES["parameters"])[1]) == {"spot"}


def test_entity_matching_and_fiscal_coverage() -> None:
    """Retain exact identities and reject an empty or unparseable SDN file."""
    directory = fixtures("tickers.json")
    assert find_cik(directory, "Example Air Cargo, Inc.") == "9999900001"
    directory["1"] = {"cik_str": 9999900088, "title": "Example Air Cargo Inc."}
    assert find_cik(directory, "Example Air Cargo Inc.") is None
    with pytest.raises(FetchError):
        sdn_entities(b"<html>Access denied</html>")
    names = sdn_entities((FIXTURES / "ofac_sdn.csv").read_bytes() + b"\x1a\r\n")
    assert len(names) == 1
    assert "EXAMPLE COASTAL HOLDINGS INC" in names
    provider = Providers(CONFIG, FIXTURES, "2026-12-04T12:00:00Z", None)
    with pytest.raises(FileNotFoundError):
        provider.companyfacts("9999999999")


def _http_response(status: int, body: bytes = b"{}", **headers: str) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response._content = body
    response._content_consumed = True
    response.headers.update(headers)
    return response


def test_provider_network_allowlist_and_cache(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Exercise live adapter routing via mock responses and reject unknown hosts."""
    current = datetime.now(UTC).isoformat()
    hits: list[tuple[str, str, Any]] = []
    actions: dict[str, Callable[[], requests.Response]] = {
        CONFIG["sec"]["tickers"]: lambda: _http_response(
            200,
            (FIXTURES / "tickers.json").read_bytes(),
        ),
        CONFIG["eia"]["jet"]["url"]: lambda: _http_response(
            200,
            (FIXTURES / "eia_jet.xls").read_bytes(),
        ),
        CONFIG["ofac"]["sdn"]: lambda: _http_response(
            302,
            Location="https://wc2h-sls-prod-public-published.s3.us-gov-west-1.amazonaws.com/x",
        ),
        "https://wc2h-sls-prod-public-published.s3.us-gov-west-1.amazonaws.com/x": lambda: (
            _http_response(200, (FIXTURES / "ofac_sdn.csv").read_bytes())
        ),
        CONFIG["usaspending"]["toptier"]: lambda: _http_response(
            200,
            (FIXTURES / "toptier_agencies.json").read_bytes(),
        ),
        CONFIG["usaspending"]["funding"]: lambda: _http_response(
            200,
            (FIXTURES / "funding_example-air-cargo-inc_2026-09-30_1.json").read_bytes(),
        ),
    }
    session = requests.Session()
    client = HttpClient(root=ROOT, cache_dir=tmp_path, session=session)
    monkeypatch.setenv("SL_USER_AGENT", "Example Org research contact@example.com")

    def mocked_session(method: str, url: str, **kwargs: Any) -> requests.Response:
        hits.append((method, requests.utils.urlparse(url).hostname, kwargs["json"]))
        if url == CONFIG["sec"]["tickers"]:
            assert kwargs["headers"]["User-Agent"].endswith("contact@example.com")
        return actions[url]()

    monkeypatch.setattr(session, "request", mocked_session)
    provider = Providers(CONFIG, FIXTURES, current, client)
    air = Partner(
        name="Example Air Cargo, Inc.",
        mode="air",
        filer_type="sec_10k",
        country="US",
        source_url="https://example.com/",
    )
    assert provider.cik(air) == "9999900001"
    assert provider.prices("jet")[0]
    assert client.fetch(CONFIG["eia"]["jet"]["url"]).content
    assert provider.sanctions()[0]
    scoped = ("synthetic-child-C", "DEMO00000001", [REF])
    spending = provider.funding(
        scoped, date(2025, 10, 1), date(2026, 9, 30), "example-air-cargo-inc"
    )
    assert spending.amounts["097"] > 0
    assert hits[-1][2]["filters"]["recipient_id"] == "synthetic-child-C"
    assert hits[-1][2]["spending_level"] == "transactions"
    assert sum(host == "www.eia.gov" for _, host, _ in hits) == 1
    assert {entry[1] for entry in hits} <= set(client.allowed_hosts)
    actions[CONFIG["ofac"]["sdn"]] = lambda: _http_response(
        302,
        Location="https://unapproved.invalid/external",
    )
    with pytest.raises(FetchError, match="not listed"):
        provider.sanctions()
    assert "unapproved.invalid" not in {entry[1] for entry in hits}


def test_unlisted_funding_agency_counts_outside_defense(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An agency missing from the reference neither stops the year nor joins DoD."""
    rows = [
        {"amount": 5850000, "id": 1173},
        {"amount": -2561.08, "id": 1412, "name": "Corps of Engineers - Civil Works"},
    ]
    payloads = {
        CONFIG["usaspending"]["toptier"]: (FIXTURES / "toptier_agencies.json").read_bytes(),
        CONFIG["usaspending"]["funding"]: json.dumps(
            {"page_metadata": {"hasNext": False}, "results": rows}
        ).encode(),
    }
    session = requests.Session()
    monkeypatch.setattr(
        session, "request", lambda method, url, **kwargs: _http_response(200, payloads[url])
    )
    client = HttpClient(root=ROOT, cache_dir=tmp_path, session=session)
    provider = Providers(CONFIG, FIXTURES, datetime.now(UTC).isoformat(), client)
    scoped = ("synthetic-child-C", "DEMO00000001", [REF])
    spending = provider.funding(scoped, date(2025, 10, 1), date(2026, 9, 30), "example")
    assert spending.amounts["097"] == 5850000
    assert spending.amounts["agency id 1412"] == Decimal("-2561.08")
    assert "Corps of Engineers - Civil Works (id 1412)" in spending.sources[0].note
    observed = funding_observations(spending, "097")
    assert observed["defense_obligations"].value == 5850000


def test_http_retries(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Back off for temporary responses and preserve the original retrieval time."""
    session = requests.Session()
    clock = {"now": 0.0}
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        clock["now"] += seconds

    client = HttpClient(
        root=ROOT, cache_dir=tmp_path, session=session, sleep=sleep, clock=lambda: clock["now"]
    )
    responses = iter(
        [
            _http_response(429, **{"Retry-After": "2"}),
            _http_response(503),
            _http_response(200, b'{"ok": true}'),
        ]
    )
    monkeypatch.setattr(session, "request", lambda *a, **kw: next(responses))
    url = CONFIG["usaspending"]["toptier"]
    first = client.fetch(url)
    assert first.json() == {"ok": True}
    again = client.fetch(url)
    assert (again.content, again.retrieved_at, again.from_cache) == (
        first.content,
        first.retrieved_at,
        True,
    )
    assert slept == [2, 2]


def test_curated_records_carry_their_verification_day() -> None:
    from steady_lift.snapshot.models import verified_stamp

    assert verified_stamp(date(2026, 12, 4), "Partner X") == "2026-12-04T00:00:00Z"
    with pytest.raises(ValueError, match="verified_on"):
        verified_stamp(None, "Partner X")


SEED_LISTS = ROOT / "data" / "universe"
private_seed_lists = pytest.mark.skipif(
    not (SEED_LISTS / "partners.csv").is_file(),
    reason="lists of real companies live in the private repository",
)


def test_public_seed_examples_are_fictional() -> None:
    rows = read_rows(ROOT / "data/synthetic/synthetic_partners.csv", Partner)
    assert len(rows) == 5
    assert all(row.name.startswith("Example ") for row in rows)
    assert {row.mode for row in rows} >= {"air", "sea"}


def test_live_run_without_seed_list_explains_where_it_lives(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["snapshot", "--universe", str(tmp_path / "missing.csv"), "--out", str(tmp_path)])
    assert code == 1
    assert "ships no lists of real companies" in capsys.readouterr().err


def test_live_run_without_contact_email_stops_before_any_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    universe = tmp_path / "partners.csv"
    universe.write_text("name\n", encoding="utf-8")
    monkeypatch.setenv("SL_USER_AGENT", "Example Org ")
    code = main(["snapshot", "--universe", str(universe), "--out", str(tmp_path / "out")])
    assert code == 1
    assert "contact email" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


@private_seed_lists
def test_private_seed_list_covers_air_and_sea() -> None:
    rows = read_rows(SEED_LISTS / "partners.csv", Partner)
    assert len(rows) >= 15
    assert {row.mode for row in rows} >= {"air", "sea"}
    assert all(row.source_url.startswith("https://") for row in rows)


@private_seed_lists
def test_private_seed_lists_carry_their_verification_day() -> None:
    for name in ("partners", "identities", "capacity"):
        with (SEED_LISTS / f"{name}.csv").open(encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream))
        assert rows and all(date.fromisoformat(row["verified_on"]) for row in rows), name
