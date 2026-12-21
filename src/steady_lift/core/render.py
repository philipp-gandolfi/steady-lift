"""Write HTML, JSON and CSV outputs and the site index.

Output is deterministic: sorted keys, fixed newlines, no NaN and no wall-clock
time unless the caller passes one. Files are replaced atomically. CSV cells that
a spreadsheet would read as a formula are neutralized.
"""

from __future__ import annotations

import csv
import json
import os
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape
from pydantic import BaseModel

from .. import __version__
from . import repo_root
from .bands import BAND_WORDS, WORDS
from .schema import SCHEMA_VERSION, Finding

DISCLAIMER = (
    "Independent prototype by Gandolfi Insight. Not affiliated with or endorsed by "
    "USTRANSCOM, DLA, CDAO or the U.S. Department of War."
)
BAND_LABELS = dict(BAND_WORDS)
MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
MODE_LABELS = {"air": "Air", "sea": "Ocean", "multimodal": "Multimodal"}
FILER_LABELS = {
    "sec_10k": "SEC Form 10-K filer",
    "sec_20f": "SEC Form 20-F filer",
    "non_sec": "Non-SEC filer",
    "private": "Private company",
    "unknown": "Filer type unknown",
}
# Runs the public site accepts: offline runs read only data/synthetic and tests/fixtures.
PUBLIC_MODES = frozenset({"offline"})
MODULES: tuple[tuple[str, str, str, str], ...] = (
    (
        "snapshot",
        "Partner Snapshot",
        "SL-A",
        "Dated, source-linked review records for commercial air and ocean carriers.",
    ),
    (
        "dependency",
        "Dependency Check",
        "SL-B",
        "Vendor groups whose agency obligations are large relative to reported revenue.",
    ),
    (
        "visibility",
        "Visibility Bridge",
        "SL-C",
        "Missing, late and invalid milestones in commercial freight feeds.",
    ),
)
CSV_FIELDS = [
    "entity_name",
    "entity_cik",
    "entity_uei",
    "entity_country",
    "entity_parent",
    "entity_filer_type",
    "indicator_key",
    "indicator_label",
    "value",
    "unit",
    "period",
    "band",
    "rationale",
    "source_datasets",
    "source_urls",
    "coverage",
    "flags",
    "generated_at",
]


def prose_date(value: str | date) -> str:
    """Format an ISO date or timestamp as a locale-independent English prose date.

    A value that is not an ISO date is returned unchanged, so a page never fails
    on an unexpected label; Jinja autoescaping still applies to it.
    """
    if isinstance(value, date):
        day = value
    else:
        try:
            day = date.fromisoformat(str(value)[:10])
        except ValueError:
            return str(value)
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def prose_timestamp(value: str) -> str:
    """Format an ISO timestamp in prose, retaining its time and UTC offset."""
    try:
        instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value
    zone = instant.strftime("%z")
    label = "UTC" if zone == "+0000" else f"UTC{zone[:3]}:{zone[3:]}" if zone else ""
    return f"{prose_date(instant)} {instant:%H%M} {label}".rstrip()


def to_jsonable(obj: Any) -> Any:
    """Convert pydantic models, lists and mappings to plain JSON values."""
    if isinstance(obj, BaseModel):
        return obj.model_dump(mode="json")
    if isinstance(obj, Mapping):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [to_jsonable(v) for v in obj]
    return obj


def write_text(path: Path | str, text: str) -> Path:
    """Write a UTF-8 file with LF line ends, replacing it atomically."""
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        dir=file.parent, delete=False, mode="w", encoding="utf-8", newline="\n"
    ) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(text)
            handle.close()
            os.chmod(temporary, 0o644)  # readable like any published page, not 0600
            os.replace(temporary, file)
        finally:
            temporary.unlink(missing_ok=True)
    return file


def write_json(path: Path | str, obj: Any) -> Path:
    """Write JSON with sorted keys and two-space indent. NaN and infinity raise ValueError."""
    text = json.dumps(
        to_jsonable(obj), sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False
    )
    return write_text(path, text + "\n")


def safe_cell(value: Any) -> Any:
    """Keep a spreadsheet from reading imported text as a formula."""
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def write_csv(
    path: Path | str,
    fieldnames: Sequence[str],
    rows: Iterable[Mapping[str, Any]],
    *,
    disclaimer: str | None = None,
) -> Path:
    """Write a CSV file with a fixed column order. None becomes an empty cell.

    An optional disclaimer column follows SL-A without inserting metadata rows.
    Rows stream to a temporary file so large audit trails never have to fit in memory.
    """
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        dir=file.parent, delete=False, mode="w", encoding="utf-8", newline=""
    ) as handle:
        temporary = Path(handle.name)
        try:
            columns = list(fieldnames)
            if disclaimer is not None and "disclaimer" not in columns:
                columns.append("disclaimer")
            writer = csv.DictWriter(handle, fieldnames=columns, lineterminator="\n")
            writer.writeheader()
            for row in rows:
                if disclaimer is not None:
                    row = {**row, "disclaimer": disclaimer}
                writer.writerow(
                    {k: "" if row.get(k) is None else safe_cell(row.get(k)) for k in columns}
                )
            handle.close()
            os.chmod(temporary, 0o644)  # readable like any published page, not 0600
            os.replace(temporary, file)
        finally:
            temporary.unlink(missing_ok=True)
    return file


def findings_rows(findings: Iterable[Finding]) -> list[dict[str, Any]]:
    """Flatten findings to one row per entity and indicator."""
    rows: list[dict[str, Any]] = []
    for finding in findings:
        entity = finding.entity
        base = {
            "entity_name": entity.name,
            "entity_cik": entity.cik,
            "entity_uei": entity.uei,
            "entity_country": entity.country,
            "entity_parent": entity.parent,
            "entity_filer_type": entity.filer_type,
            "coverage": finding.coverage,
            "flags": " ".join(finding.flags),
            "generated_at": finding.generated_at,
        }
        for ind in finding.indicators:
            rows.append(
                {
                    **base,
                    "indicator_key": ind.key,
                    "indicator_label": ind.label,
                    "value": ind.value,
                    "unit": ind.unit,
                    "period": ind.period,
                    "band": ind.band,
                    "rationale": ind.rationale,
                    "source_datasets": " | ".join(s.dataset for s in ind.sources),
                    "source_urls": " | ".join(s.url for s in ind.sources),
                }
            )
    return rows


def write_findings(
    out_dir: Path | str, module: str, findings: Sequence[Finding], *, mode: str
) -> tuple[Path, Path]:
    """Write findings.json and findings.csv for one module run.

    The mode (offline, live or local) is required: the site index reads it to keep
    live and customer runs off the public site.
    """
    out = Path(out_dir)
    payload = {
        "module": module,
        "mode": mode,
        "schema_version": SCHEMA_VERSION,
        "findings": list(findings),
    }
    json_path = write_json(out / "findings.json", payload)
    csv_path = write_csv(out / "findings.csv", CSV_FIELDS, findings_rows(findings))
    return json_path, csv_path


def environment(root: Path | None = None) -> Environment:
    """Return the Jinja2 environment for the templates folder of the repository."""
    env = Environment(
        loader=FileSystemLoader(str((root or repo_root()) / "templates")),
        autoescape=select_autoescape(["html"]),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )
    env.globals.update(version=__version__, disclaimer=DISCLAIMER, band_labels=BAND_LABELS)
    env.globals.update(mode_labels=MODE_LABELS, filer_labels=FILER_LABELS, comparison_words=WORDS)
    env.filters.update(prose_date=prose_date, prose_timestamp=prose_timestamp)
    return env


def render_page(
    template: str, out_path: Path | str, *, root: Path | None = None, **context: Any
) -> Path:
    """Render one template to a self-contained HTML file."""
    html = environment(root).get_template(template).render(**context)
    return write_text(out_path, html)


class PublicationError(ValueError):
    """A live or customer run was about to enter the public demo site."""


def _blocked(cards: Sequence[Mapping[str, Any]]) -> list[str]:
    """Built modules whose run is not a synthetic offline demo, or cannot be verified."""
    return [
        f"{card['code']} ({card['mode'] or 'no findings.json'})"
        for card in cards
        if card["built"] and card["mode"] not in PUBLIC_MODES
    ]


def build_site(
    out_dir: Path | str, *, root: Path | None = None, include_live: bool = False
) -> Path:
    """Write site/index.html with one card per module, built or not.

    The public site takes synthetic offline demos only, because live runs name real
    companies. A private bundle that includes live or customer runs needs include_live.
    """
    out = Path(out_dir)
    cards = []
    for slug, name, code, summary in MODULES:
        findings_file = out / slug / "findings.json"
        info: dict[str, Any] = {
            "slug": slug,
            "name": name,
            "code": code,
            "summary": summary,
            "built": (out / slug / "index.html").is_file(),
            "generated_at": None,
            "count": None,
            "mode": None,
        }
        if findings_file.is_file():
            data = json.loads(findings_file.read_text(encoding="utf-8"))
            items = data.get("findings", []) if isinstance(data, dict) else data
            info["count"] = len(items)
            stamps = sorted({i.get("generated_at") for i in items if isinstance(i, dict)} - {None})
            info["generated_at"] = stamps[-1] if stamps else None
            info["mode"] = data.get("mode") if isinstance(data, dict) else None
        cards.append(info)
    blocked = _blocked(cards)
    if blocked and not include_live:
        raise PublicationError(
            "The public site takes synthetic offline demos only. Not a demo: "
            f"{', '.join(blocked)}. For a private bundle, use --include-live."
        )
    return render_page(
        "site/index.html",
        out / "index.html",
        root=root,
        page_title="Steady Lift",
        module_name="Steady Lift",
        run_date=None,
        data_window=None,
        mode=None,
        cards=cards,
        audience="private" if blocked else "public",
    )
