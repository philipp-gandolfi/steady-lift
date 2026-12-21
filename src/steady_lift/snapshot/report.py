"""Render local HTML pages and flat, versioned downloads."""

import json
from collections import OrderedDict
from pathlib import Path
from urllib.parse import urlsplit

from steady_lift.core.bands import load_thresholds
from steady_lift.core.provenance import Source
from steady_lift.core.render import BAND_LABELS, environment, write_csv, write_json, write_text
from steady_lift.core.schema import Indicator

from .models import Change, Portfolio, Snapshot
from .scoring import SPECS

GROUPS = {
    "A": "Financial indicators",
    "B": "Federal obligations",
    "C": "Fuel exposure",
    "D": "Public disclosures and screening",
    "Capacity": "Reported commercial capacity",
}
FLAGS = {
    "distress_zone": "Altman Z″ below review threshold",
    "multiple_red_bands": "Several indicators in Review",
    "bankruptcy_filing": "Bankruptcy disclosure (Form 8-K, Item 1.03)",
    "new_cyber_filing": "New cybersecurity disclosure (Form 8-K, Item 1.05)",
    "short_cash_runway": "Low cash expense coverage",
}


def value_text(record: Indicator) -> str:
    """Render a point with readable precision and its display unit."""
    if record.value is None:
        return "—"
    signed = record.key in {
        "margin_trend",
        "revenue_yoy",
        "capacity_yoy",
        "jet_deviation",
        "brent_deviation",
        "fuel_ebit_delta",
    }
    sign = "+" if signed and record.value > 0 else ""
    if record.unit == "usd":
        sign = "−" if record.value < 0 else sign
        if record.label.endswith(("(USD/gal)", "(USD/bbl)")):
            return f"{sign}${abs(record.value):,.3f}"
        return f"{sign}${abs(record.value):,.0f}"
    if record.unit == "pct":
        unit = " pp" if record.key == "margin_trend" else "%"
        return f"{sign}{record.value:,.1f}{unit}"
    if record.unit == "count":
        return f"{record.value:,.0f}"
    suffix = {"ratio": "×", "days": " days", "quarters": " quarters"}.get(record.unit, "")
    if record.key == "altman_z":
        suffix = ""
    return f"{sign}{record.value:,.2f}{suffix}"


def band_text(record: Indicator) -> str:
    """Label the band; a value without a band rule is shown as context, not as missing."""
    if record.band == "n/a" and record.value is not None:
        return "Reference only"
    return BAND_LABELS[record.band]


def change_text(change: Change, side: str) -> str:
    """Render a comparison with the exact same values and bands as the detail view."""
    record = change.before_indicator if side == "before" else change.after_indicator
    if record is None:
        return "Data unavailable"
    return f"{value_text(record)} · {record.period or 'undated'} · {band_text(record)}"


def _href(value: str) -> str | None:
    if value == "method.html#coverage":
        return "../method.html#coverage"
    if urlsplit(value).scheme == "https":
        return value
    return None


def _sources(report: Snapshot) -> list[tuple[Source, list[str]]]:
    sources: OrderedDict[tuple[str, str], tuple[Source, list[str]]] = OrderedDict()
    refs = [*report.identity_sources, *report.coverage_sources]
    refs.extend(source for row in [*report.indicators, *report.history] for source in row.sources)
    refs.extend(source for change in report.changes for source in change.sources)
    for ref in refs:
        _, notes = sources.setdefault((ref.dataset, ref.url), (ref, []))
        if ref.note and ref.note not in notes:
            notes.append(ref.note)
    return list(sources.values())


def render(portfolio: Portfolio, root: Path, out: Path) -> None:
    """Render the full site and publish machine state after the reports are written."""
    env = environment(root)
    env.globals.update(
        value_text=value_text,
        band_text=band_text,
        change_text=change_text,
        flags=FLAGS,
        href=_href,
        run_date=portfolio.generated_at[:10],
        data_window=portfolio.data_window,
        mode=portfolio.mode,
        method=load_thresholds(root / "config/thresholds.yaml", "snapshot"),
    )
    files = {
        "index.html": env.get_template("snapshot/index.html").render(
            portfolio=portfolio,
            method_link="method.html",
        ),
        "method.html": env.get_template("snapshot/method.html").render(
            portfolio=portfolio,
            method_link="method.html",
        ),
        "methodology-snapshot.md": (root / "docs/methodology-snapshot.md").read_text(
            encoding="utf-8"
        ),
    }
    rows = []
    partner_rows = {}
    for finding in portfolio.findings:
        source_list = _sources(finding)
        references = {
            (source.dataset, source.url): number
            for number, (source, _) in enumerate(source_list, start=1)
        }
        groups = {
            group: [record for record in finding.indicators if SPECS[record.key][2] == section]
            for section, group in GROUPS.items()
        }
        files[f"partners/{finding.slug}.html"] = env.get_template("snapshot/partner.html").render(
            portfolio=portfolio,
            finding=finding,
            groups=groups,
            source_list=source_list,
            reference=references,
            method_link="../method.html",
        )
        current_rows = []
        for kind, observations in (("current", finding.indicators), ("history", finding.history)):
            for item in observations:
                current_rows.append(
                    {
                        "schema_version": finding.schema_version,
                        "generated_at": finding.generated_at,
                        "partner": finding.entity.name,
                        "mode": finding.mode,
                        "filer_type": finding.entity.filer_type,
                        "coverage": finding.coverage,
                        "run_scope": portfolio.mode,
                        "series": kind,
                        "section": SPECS[item.key][2],
                        "key": item.key,
                        "label": item.label,
                        "value": item.value,
                        "unit": item.unit,
                        "period": item.period,
                        "band": item.band,
                        "rationale": item.rationale,
                        "flags": "|".join(finding.flags),
                        "sources": json.dumps(
                            [ref.model_dump() for ref in item.sources],
                            ensure_ascii=False,
                            sort_keys=True,
                        ),
                        "coverage_sources": json.dumps(
                            [ref.model_dump() for ref in finding.coverage_sources],
                            ensure_ascii=False,
                            sort_keys=True,
                        ),
                        "disclaimer": portfolio.disclaimer,
                    }
                )
        partner_rows[finding.slug] = current_rows
        rows.extend(current_rows)
    for filepath, value in files.items():
        write_text(out / filepath, value)
    for finding in portfolio.findings:
        local_rows = partner_rows[finding.slug]
        write_csv(out / "partners" / f"{finding.slug}.csv", list(local_rows[0]), local_rows)
        write_json(
            out / "partners" / f"{finding.slug}.json",
            {
                "run_scope": portfolio.mode,
                "disclaimer": portfolio.disclaimer,
                **finding.model_dump(mode="json"),
            },
        )
    write_csv(out / "findings.csv", list(rows[0]), rows)
    write_json(out / "findings.json", portfolio.model_dump(mode="json"))
