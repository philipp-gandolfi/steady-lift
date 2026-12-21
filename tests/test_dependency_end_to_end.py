"""Dependency CLI regression tests using only synthetic inputs."""

import csv
import json

import pytest
import requests

from steady_lift.cli import main

ARGS = ["dependency", "--agency-subtier", "97AS", "--fiscal-year", "2025", "--top", "50"]


def test_offline_outputs_are_reproducible_and_auditable(tmp_path, monkeypatch):
    def deny(*_args, **_kwargs):
        pytest.fail("Offline run attempted a network call")

    monkeypatch.setattr(requests.Session, "request", deny)
    first, second = tmp_path / "first", tmp_path / "second"
    for folder in (first, second):
        assert main([*ARGS, "--out", str(folder), "--offline"]) == 0
    for name in (
        "index.html",
        "findings.json",
        "audit_trail.csv",
        "findings.csv",
        "methodology-dependency.md",
    ):
        assert (first / name).read_bytes() == (second / name).read_bytes()

    raw = (first / "findings.json").read_text()
    result = json.loads(
        raw, parse_constant=lambda value: pytest.fail(f"Non-finite constant {value}")
    )
    assert result["schema_version"] == "1.0"
    assert result["agency"] == "97AS"
    assert result["mode"] == "offline"
    assert result["generated_at"] == "2026-12-04T12:00:00Z"
    findings = {item["group_key"]: item for item in result["findings"]}
    assert len(findings) == 14
    by_rank = result["findings"]
    assert [item["rank"] for item in by_rank] == list(range(1, 15))
    config = result["thresholds"]["bands"]
    bands = {rule["band"] for rule in config.values()}
    for finding in by_rank:
        for indicator in finding["indicators"]:
            assert indicator["sources"]
            assert all(source["url"].startswith("https://") for source in indicator["sources"])
            assert indicator["band"] in bands
    alder = findings["EXAMPL000001"]
    assert alder["net_usd"] == "80000000"
    assert len(alder["child_ueis"]) == 2
    indicators = {i["key"]: i for i in alder["indicators"]}
    assert indicators["dependency_ratio"]["value"] == pytest.approx(80 / 120)
    assert indicators["dependency_ratio"]["band"] == "red"
    assert indicators["fixed_price_share"]["value"] == pytest.approx(45 / 90)
    assert indicators["cost_reimbursement_share"]["value"] == pytest.approx(30 / 90)
    assert sum(
        indicators[key]["value"]
        for key in ("fixed_price_share", "cost_reimbursement_share", "other_pricing_share")
    ) == pytest.approx(1)
    assert "private_no_sec" in findings["EXAMPL000003"]["flags"]
    assert findings["EXAMPL000004"]["match"]["method"] == "ambiguous_name"
    assert findings["EXAMPL000014"]["match"]["method"] == "fuzzy_name"
    assert findings["EXAMPL000014"]["match"]["cik"] is None
    assert "unverified_issuer" in findings["EXAMPL000014"]["flags"]
    assert findings["EXAMPL000005"]["revenue"]["taxonomy"] == "ifrs-full"
    assert "proxy_above_one" in findings["EXAMPL000012"]["flags"]
    assert "potential_related_party_review" in findings["EXAMPL000006"]["flags"]
    assert "high_cost_reimbursement_share" in findings["EXAMPL000002"]["flags"]
    assert findings["EXAMPL000008"]["match"]["method"] == "manual_override"
    assert all(row["status"] == "Needs human review" for row in result["review_queue"])

    with (first / "audit_trail.csv").open() as stream:
        audit = list(csv.DictReader(stream))
    types = {row["record_type"] for row in audit}
    assert types == {
        "run",
        "transaction_batch",
        "vendor_rollup",
        "action",
        "issuer_match",
        "revenue_fact",
        "indicator",
    }
    run = json.loads(audit[0]["details_json"])
    assert run["excluded_rows"] == 1
    assert sum(row["record_type"] == "action" for row in audit) == 18
    assert all(row["source_url"] and row["retrieved_at"] for row in audit)
    assert "John Doe" not in (first / "audit_trail.csv").read_text()
    with (first / "findings.csv").open() as stream:
        assert len(list(csv.DictReader(stream))) == 14 * 8
    html = (first / "index.html").read_text()
    assert "Synthetic demonstration" in html and "Potential – review" in html
    assert "<script src" not in html and '<link rel="stylesheet"' not in html


def test_compact_audit_and_landing_page(tmp_path):
    output = tmp_path / "dependency"
    args = ["dependency", "--top", "1", "--out", str(output), "--offline", "--compact-audit"]
    assert main(args) == 0
    result = json.loads((output / "findings.json").read_text())
    assert len(result["findings"]) == 1
    with (output / "audit_trail.csv").open() as stream:
        types = [row["record_type"] for row in csv.DictReader(stream)]
    assert types.count("vendor_rollup") == 14
    assert types.count("action") == 4
    assert main(["site", "--out", str(tmp_path)]) == 0
    assert 'href="dependency/index.html"' in (tmp_path / "index.html").read_text()


def test_live_requires_configured_edgar_user_agent(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("SL_USER_AGENT", raising=False)
    assert main([*ARGS, "--out", str(tmp_path / "out")]) == 1
    assert "SL_USER_AGENT" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_benchmark_runs_offline_and_reports_measurements(tmp_path):
    from steady_lift.dependency.benchmark import main as benchmark

    report = tmp_path / "benchmark.json"
    assert benchmark(["--vendors", "40", "--repeat", "1", "--out", str(report)]) == 0
    result = json.loads(report.read_text())
    (run,) = result["runs"]
    assert result["offline"] is True and result["vendors"] == 40
    assert run["groups"] == 40 and run["transactions"] == 120
    assert run["issuer_matches"] == 36 and run["fuzzy_matches"] == 4
    assert run["total_seconds"] >= run["rollup_match_score_seconds"] > 0
    assert result["hardware"]["logical_cpus"] >= 1


def test_default_fiscal_year_waits_for_dod_publication():
    from datetime import date

    from steady_lift.dependency import latest_published_fiscal_year, window_notice

    # FY2026 ended on 30 September 2026; its DoD actions are public about 90 days later.
    assert latest_published_fiscal_year(95, date(2026, 12, 4)) == 2025
    assert latest_published_fiscal_year(95, date(2027, 1, 2)) == 2025
    assert latest_published_fiscal_year(95, date(2027, 1, 3)) == 2026
    assert latest_published_fiscal_year(95, date(2027, 9, 30)) == 2026
    assert latest_published_fiscal_year(95, date(2027, 10, 1)) == 2026
    assert "FY2026 may be incomplete" in window_notice(2026, 95, date(2026, 12, 4))
    assert window_notice(2025, 95, date(2026, 12, 4)) is None
