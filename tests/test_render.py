"""Outputs are deterministic, escaped, safe for spreadsheets and carry the disclaimer."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from steady_lift.core.render import (
    DISCLAIMER,
    PublicationError,
    build_site,
    render_page,
    safe_cell,
    write_csv,
    write_findings,
    write_json,
)
from steady_lift.core.schema import EntityRef, Finding, Indicator, Source

SRC = Source(
    dataset="SEC EDGAR XBRL companyfacts",
    url="https://data.sec.gov/api/xbrl/companyfacts/CIK0000000001.json",
    retrieved_at="2026-12-01T00:00:00Z",
)


def finding() -> Finding:
    inds = [
        Indicator(
            key="liquidity.current_ratio",
            label="Current ratio",
            value=0.94,
            unit="ratio",
            period="2026-Q3",
            band="red",
            rationale="Below the review level.",
            sources=[SRC],
        ),
        Indicator(
            key="leverage.debt_to_ebitda",
            label="Debt to EBITDA",
            value=None,
            unit="ratio",
            period=None,
            band="n/a",
            rationale="No usable value.",
            sources=[SRC],
        ),
    ]
    return Finding(
        entity=EntityRef(name="Example Air Cargo Inc.", cik="0000000001", filer_type="sec_10k"),
        indicators=inds,
        flags=["liquidity_review"],
        coverage=0.5,
        generated_at="2026-12-01T00:00:00Z",
    )


def test_write_json_is_deterministic_and_rejects_nan(tmp_path: Path) -> None:
    path = write_json(tmp_path / "a.json", {"b": 1, "a": [1.5, None]})
    first = path.read_bytes()
    write_json(path, {"a": [1.5, None], "b": 1})
    assert path.read_bytes() == first
    assert first.endswith(b"\n")
    assert first.index(b'"a"') < first.index(b'"b"')
    with pytest.raises(ValueError):
        write_json(tmp_path / "nan.json", {"x": float("nan")})
    assert not list(tmp_path.glob("tmp*"))


def test_write_csv_empties_none_and_neutralizes_formulas(tmp_path: Path) -> None:
    rows = [{"a": 1, "b": None, "c": "=SUM(A1)"}, {"a": -2.5, "b": "@cmd", "c": "+1"}]
    path = write_csv(tmp_path / "a.csv", ["a", "b", "c"], rows)
    assert path.read_text() == "a,b,c\n1,,'=SUM(A1)\n-2.5,'@cmd,'+1\n"
    assert safe_cell(-3) == -3
    assert safe_cell("Example") == "Example"


def test_write_findings_writes_json_and_flat_csv(tmp_path: Path) -> None:
    json_path, csv_path = write_findings(
        tmp_path / "snapshot", "snapshot", [finding()], mode="offline"
    )
    data = json.loads(json_path.read_text())
    assert data["schema_version"] == "1.0"
    assert data["module"] == "snapshot"
    assert data["findings"][0]["entity"]["name"] == "Example Air Cargo Inc."
    assert all(ind["sources"] for f in data["findings"] for ind in f["indicators"])
    with csv_path.open() as handle:
        rows = list(csv.DictReader(handle))
    assert [r["indicator_key"] for r in rows] == [
        "liquidity.current_ratio",
        "leverage.debt_to_ebitda",
    ]
    assert rows[0]["source_datasets"] == "SEC EDGAR XBRL companyfacts"
    assert rows[1]["value"] == ""


def test_page_shows_bands_sources_and_disclaimer(tmp_root: Path) -> None:
    (tmp_root / "templates" / "probe.html").write_text(
        '{% extends "base.html" %}{% from "_macros.html" import band_chip, source_list %}'
        "{% block body %}{{ band_chip('red') }}{{ band_chip('n/a') }}"
        "{{ source_list(sources) }}{% endblock %}"
    )
    html = render_page(
        "probe.html",
        tmp_root / "out.html",
        root=tmp_root,
        run_date="2026-12-04",
        data_window="FY2026",
        mode="offline",
        sources=[SRC],
    ).read_text()
    assert 'class="badge red">Review</span>' in html
    assert 'class="badge na">Data unavailable</span>' in html
    assert DISCLAIMER in html
    assert "Synthetic demonstration · built offline" in html
    assert '<p class="synthetic-badge" role="note">Synthetic example</p>' in html
    assert '@top-right{content:"Synthetic example"' in html
    assert "Report generated 4 December 2026 · FY2026" in html
    assert "Steady Lift 0.1.0" in html
    assert 'href="https://data.sec.gov/api/xbrl/companyfacts/CIK0000000001.json"' in html


def test_page_escapes_html(tmp_root: Path) -> None:
    html = render_page(
        "base.html",
        tmp_root / "out.html",
        root=tmp_root,
        run_date="<script>alert(1)</script>",
        data_window=None,
        mode=None,
    ).read_text()
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<script>alert(1)" not in html
    assert "Synthetic example" not in html


def test_build_site_lists_built_and_missing_modules(tmp_root: Path) -> None:
    site = tmp_root / "site"
    write_findings(site / "snapshot", "snapshot", [finding()], mode="offline")
    (site / "snapshot" / "index.html").write_text("<!doctype html>")
    index = build_site(site, root=tmp_root).read_text()
    assert 'href="snapshot/index.html"' in index
    assert "1 record" in index
    assert "1 records" not in index
    assert index.count("Report unavailable for this run.") == 2
    assert build_site(site, root=tmp_root).read_text() == index


def built(site: Path, slug: str, mode: str | None) -> None:
    """A module folder as a run leaves it; mode None leaves out findings.json."""
    folder = site / slug
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "index.html").write_text("<!doctype html>")
    if mode is not None:
        write_findings(folder, slug, [finding()], mode=mode)


def test_public_site_says_it_holds_synthetic_data_only(tmp_root: Path) -> None:
    site = tmp_root / "site"
    built(site, "snapshot", "offline")
    built(site, "visibility", "offline")
    index = build_site(site, root=tmp_root).read_text()
    assert "fictional companies, contracts and shipments" in index
    assert "Synthetic example" in index and "Working with Gandolfi Insight" in index
    assert "Private review bundle" not in index


@pytest.mark.parametrize(
    ("slug", "mode", "named"),
    [
        ("snapshot", "live", "SL-A (live)"),
        ("dependency", "live", "SL-B (live)"),
        ("visibility", "local", "SL-C (local)"),
        ("dependency", None, "SL-B (no findings.json)"),
    ],
)
def test_public_site_refuses_live_and_customer_runs(
    tmp_root: Path, slug: str, mode: str | None, named: str
) -> None:
    site = tmp_root / "site"
    built(site, "snapshot", "offline")
    built(site, slug, mode)
    with pytest.raises(PublicationError, match=named.replace("(", r"\(").replace(")", r"\)")):
        build_site(site, root=tmp_root)
    assert not (site / "index.html").exists()


def test_private_bundle_takes_live_runs_and_says_so(tmp_root: Path) -> None:
    site = tmp_root / "site"
    built(site, "snapshot", "live")
    built(site, "visibility", "offline")
    index = build_site(site, root=tmp_root, include_live=True).read_text()
    assert "Private review bundle" in index
    assert "names real companies" in index
    assert "fictional companies" not in index
