"""SL-C end to end: generate, report, compare with the answer key, and check the outputs."""

from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path

import pytest

from steady_lift.cli import main
from steady_lift.visibility.generator import ANSWER_KEY, FILES, METADATA

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "data" / "synthetic"
OUTPUTS = (
    "events_normalized.jsonl",
    "quality.json",
    "quality.csv",
    "findings.json",
    "findings.csv",
    "index.html",
    "method.html",
    "visibility-mapping.md",
)


def report(tmp_path: Path, name: str, *extra: str, source: Path | None = None) -> Path:
    out = tmp_path / name
    path = source or DEMO / FILES["csv"]
    assert main(["visibility", "--input", str(path), "--out", str(out), *extra]) == 0
    return out


def test_demo_report_is_reproducible_and_matches_the_answer_key(tmp_path):
    first = report(tmp_path, "first", "--offline")
    second = report(tmp_path, "second", "--offline")
    for name in OUTPUTS:
        assert (first / name).read_bytes() == (second / name).read_bytes(), name

    quality = json.loads(
        (first / "quality.json").read_text(),
        parse_constant=lambda value: pytest.fail(f"non-finite number {value}"),
    )
    assert quality["mode"] == "offline" and quality["synthetic"] is True
    assert quality["as_of"] == "2026-11-30T12:00:00Z"
    key = {item["shipment_ref"]: item for item in json.loads((DEMO / ANSWER_KEY).read_text())}
    found = {item["shipment_ref"]: item for item in quality["shipments"]}
    assert found.keys() == key.keys()
    wrong = {
        ref: (sorted(found[ref]["flags"]), item["expected_flags"])
        for ref, item in key.items()
        if sorted(found[ref]["flags"]) != item["expected_flags"]
    }
    assert wrong == {}
    assert sum(not item["expected_flags"] for item in key.values()) > len(key) / 4

    feeds = {feed["feed"]: feed for feed in quality["feeds"]}
    assert set(feeds) == {"example-air", "example-ocean"}
    assert feeds["example-ocean"]["metrics"]["readiness_band"] == "amber"
    assert feeds["example-air"]["metrics"]["readiness_band"] == "green"
    assert all(len(feed["trend"]) == 4 for feed in feeds.values())

    findings = json.loads((first / "findings.json").read_text())
    rules = quality["settings"]["thresholds"]["bands"]
    for finding in findings["findings"]:
        for indicator in finding["indicators"]:
            assert indicator["sources"] and indicator["sources"][0]["url"] == FILES["csv"]
            assert quality["input"]["sha256"] in indicator["sources"][0]["note"]
            if indicator["band"] != "n/a":
                assert indicator["key"] in rules

    with (first / "quality.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert sum(row["scope"] == "feed" for row in rows) == 2
    assert sum(row["scope"] == "shipment" for row in rows) == len(key)
    events = (first / "events_normalized.jsonl").read_text().splitlines()
    assert len(events) == quality["input"]["events"]
    assert all(json.loads(line)["event_time"].endswith("Z") for line in events[:50])

    page = (first / "index.html").read_text()
    assert "Synthetic demonstration" in page and "No update after threshold" in page
    assert "Feed quality index" in page and "ITV readiness" not in page
    assert "Synthetic example" in page
    # Every column but "Next step" sorts with mouse and keyboard; priority order comes first.
    first = '<th scope="col" aria-sort="ascending"><button type="button" data-column="0">'
    assert first + "Priority" in page
    assert all(f'data-column="{column}"' in page for column in range(6))
    assert 'data-sort="1"' in page
    assert "<script src" not in page and "http://" not in page
    assert len(page) < 400_000


def test_every_format_gives_the_same_feed_measures(tmp_path):
    def measures(out: Path) -> dict:
        quality = json.loads((out / "quality.json").read_text())
        return {feed["feed"]: feed["metrics"] for feed in quality["feeds"]}

    reference = measures(report(tmp_path, "csv", "--offline"))
    for fmt in ("json", "tms"):
        assert measures(report(tmp_path, fmt, "--offline", source=DEMO / FILES[fmt])) == reference
    dcsa = report(
        tmp_path, "dcsa", "--offline", "--feed", "example-dcsa", source=DEMO / FILES["dcsa"]
    )
    quality = json.loads((dcsa / "quality.json").read_text())
    (feed,) = quality["feeds"]
    assert feed["feed"] == "example-dcsa" and feed["metrics"]["readiness"] is not None
    assert quality["input"]["format"] == "dcsa"


def test_generate_writes_the_batch_and_its_answer_key(tmp_path):
    out = tmp_path / "data"
    assert main(["visibility", "--generate", "30", "--seed", "5", "--out", str(out)]) == 0
    meta = json.loads((out / METADATA).read_text())
    assert meta == {
        "as_of": "2026-11-30T12:00:00Z",
        "fixture_version": 2,
        "seed": 5,
        "shipments": 30,
    }
    assert all((out / name).is_file() for name in FILES.values())
    again = tmp_path / "again"
    assert main(["visibility", "--generate", "30", "--seed", "5", "--out", str(again)]) == 0
    for name in [*FILES.values(), METADATA, ANSWER_KEY]:
        assert (out / name).read_bytes() == (again / name).read_bytes()


def test_local_files_need_no_metadata_and_offline_needs_the_synthetic_folder(tmp_path, capsys):
    local = tmp_path / "carrier_feed.csv"
    shutil.copyfile(DEMO / FILES["csv"], local)
    out = report(tmp_path, "local", "--as-of", "2026-11-30T12:00:00Z", source=local)
    quality = json.loads((out / "quality.json").read_text())
    assert quality["mode"] == "local" and quality["synthetic"] is False
    local_page = (out / "index.html").read_text()
    assert "Local file" in local_page and "Synthetic example" not in local_page
    assert (
        main(["visibility", "--input", str(local), "--out", str(tmp_path / "x"), "--offline"]) == 1
    )
    assert "offline runs read data/synthetic" in capsys.readouterr().err
    assert (
        main(["visibility", "--input", str(tmp_path / "none.csv"), "--out", str(tmp_path / "y")])
        == 1
    )
    with pytest.raises(SystemExit):
        main(["visibility", "--generate", "0"])


def test_site_index_links_all_three_modules(tmp_path):
    report(tmp_path, "visibility", "--offline")
    assert main(["site", "--out", str(tmp_path)]) == 0
    page = (tmp_path / "index.html").read_text()
    assert 'href="visibility/index.html"' in page and "2 records" in page


def test_benchmark_runs_offline_and_reports_measurements(tmp_path):
    from steady_lift.visibility.benchmark import main as benchmark

    record = tmp_path / "benchmark.json"
    assert benchmark(["--events", "2000", "--repeat", "1", "--out", str(record)]) == 0
    result = json.loads(record.read_text())
    (run,) = result["runs"]
    assert result["offline"] is True and run["rows"] > 1500 and run["events_per_second"] > 0
    assert result["hardware"]["logical_cpus"] >= 1
