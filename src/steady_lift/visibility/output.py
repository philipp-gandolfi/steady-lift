"""Write quality.json, quality.csv, findings.json, findings.csv and the two pages."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from steady_lift.core.render import (
    CSV_FIELDS,
    DISCLAIMER,
    environment,
    findings_rows,
    prose_timestamp,
    write_csv,
    write_json,
    write_text,
)
from steady_lift.core.schema import SCHEMA_VERSION

from .config import WEIGHTS, Settings
from .model import FLAG_LABELS, ISSUE_LABELS, REVIEW_ACTIONS, STATE_LABELS
from .pipeline import Assessment, Batch, ranked_exceptions, stamp

FEED_COLUMNS = [
    "shipments",
    "rows",
    "valid_rows",
    "rejected_rows",
    "due_milestones",
    "observed_due_milestones",
    "completeness",
    "latency_samples",
    "on_time_rows",
    "timeliness",
    "median_latency_hours",
    "p90_latency_hours",
    "comparable_pairs",
    "order_errors",
    "consistency",
    "validity",
    "invalid_identifier_rows",
    "location_issue_rows",
    "negative_latency_rows",
    "missing_reference_shipments",
    "reported_exceptions",
    "overdue_shipments",
    "gone_dark_shipments",
    "delivered_shipments",
    "flagged_shipments",
    "readiness",
    "readiness_band",
]
SHIPMENT_COLUMNS = [
    "state",
    "flags",
    "missing_milestones",
    "overdue_milestones",
    "missing_references",
    "last_actual_report",
    "hours_since_last_report",
]
QUALITY_COLUMNS = ["scope", "feed", "shipment_ref", "mode", "as_of", *SHIPMENT_COLUMNS]
QUALITY_COLUMNS += [c for c in FEED_COLUMNS if c not in QUALITY_COLUMNS]


def _joined(value: Any) -> Any:
    return "|".join(value) if isinstance(value, list) else value


def quality_rows(assessment: Assessment) -> list[dict[str, Any]]:
    """One row per feed, then one per shipment, with the same columns."""
    as_of = stamp(assessment.as_of)
    rows: list[dict[str, Any]] = []
    for feed in assessment.feeds:
        rows.append(
            {
                "scope": "feed",
                "feed": feed["feed"],
                "mode": "|".join(feed["modes"]),
                "as_of": as_of,
                **{key: feed["metrics"][key] for key in FEED_COLUMNS},
            }
        )
    for item in assessment.shipments:
        rows.append(
            {
                "scope": "shipment",
                "as_of": as_of,
                **{key: _joined(value) for key, value in item.items()},
            }
        )
    return rows


def settings_record(settings: Settings) -> dict[str, Any]:
    model = settings.model
    return {
        "gone_dark_hours": settings.gone_dark_hours,
        "on_time_hours": settings.on_time_hours,
        "eta_grace_hours": settings.eta_grace_hours,
        "weights": settings.weights,
        "milestones": {**model.milestones, "dcsa": model.dcsa.milestones},
        "references": model.references,
        "thresholds": settings.threshold_record(),
    }


def input_record(batch: Batch) -> dict[str, Any]:
    return {
        "file": batch.file_name,
        "format": batch.fmt,
        "sha256": batch.sha256,
        "bytes": batch.size_bytes,
        "rows": batch.rows,
        "events": batch.events,
        "rejected_rows": len(batch.rejections),
        "outside_event_model": batch.outside_model,
        "shipments": len(batch.logs),
        "first_received_at": stamp(batch.first_received) if batch.first_received else None,
        "last_received_at": stamp(batch.last_received) if batch.last_received else None,
    }


def _timelines(
    events_file: Path, batch: Batch, wanted: set[tuple[str, str]]
) -> dict[tuple[str, str], list[dict[str, Any]]]:
    """Events and unreadable rows of the listed shipments, read back from the JSON lines."""
    found: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    with events_file.open(encoding="utf-8") as stream:
        for line in stream:
            record = json.loads(line)
            key = (record["feed"], record["shipment_ref"])
            if key in wanted:
                found[key].append(record)
    for rejection in batch.rejections:
        key = (rejection.feed, rejection.shipment_ref)
        if key in wanted:
            found[key].append(
                {
                    "row": rejection.row,
                    "rejected": rejection.reason,
                    "received_at": stamp(rejection.received_at.timestamp())
                    if rejection.received_at
                    else None,
                }
            )
    for records in found.values():
        records.sort(key=lambda r: (r.get("event_time") or r.get("received_at") or "", r["row"]))
    return found


def write_outputs(
    out: Path,
    root: Path,
    batch: Batch,
    assessment: Assessment,
    settings: Settings,
    *,
    offline: bool,
    synthetic: bool,
) -> None:
    """Write every file except events_normalized.jsonl, which ingest() already wrote."""
    mode = "offline" if offline else "local"
    as_of = stamp(assessment.as_of)
    write_json(
        out / "quality.json",
        {
            "schema_version": SCHEMA_VERSION,
            "module": "visibility",
            "mode": mode,
            "synthetic": synthetic,
            "notice": DISCLAIMER,
            "generated_at": as_of,
            "as_of": as_of,
            "input": input_record(batch),
            "settings": settings_record(settings),
            "feeds": assessment.feeds,
            "shipments": assessment.shipments,
            "rejected_rows": [
                {
                    "row": r.row,
                    "feed": r.feed,
                    "shipment_ref": r.shipment_ref or None,
                    "reason": r.reason,
                    "received_at": stamp(r.received_at.timestamp()) if r.received_at else None,
                }
                for r in batch.rejections
            ],
        },
    )
    write_csv(out / "quality.csv", QUALITY_COLUMNS, quality_rows(assessment), disclaimer=DISCLAIMER)
    write_json(
        out / "findings.json",
        {
            "schema_version": SCHEMA_VERSION,
            "module": "visibility",
            "mode": mode,
            "disclaimer": DISCLAIMER,
            "generated_at": as_of,
            "findings": [finding.model_dump(mode="json") for finding in assessment.findings],
        },
    )
    write_csv(
        out / "findings.csv", CSV_FIELDS, findings_rows(assessment.findings), disclaimer=DISCLAIMER
    )

    exceptions = ranked_exceptions(assessment.shipments, settings.model.exceptions_shown)
    wanted = {(item["feed"], item["shipment_ref"]) for item in exceptions}
    timelines = _timelines(out / "events_normalized.jsonl", batch, wanted)
    env = environment(root)
    env.globals.update(
        run_date=as_of[:10],
        data_window=f"Cutoff {prose_timestamp(as_of)}",
        mode=mode,
        method_link="method.html",
        flag_labels=FLAG_LABELS,
        state_labels=STATE_LABELS,
        issue_labels=ISSUE_LABELS,
        review_actions=REVIEW_ACTIONS,
    )
    flagged_total = sum(feed["metrics"]["flagged_shipments"] for feed in assessment.feeds)
    context = {
        "batch": batch,
        "input": input_record(batch),
        "synthetic": synthetic,
        "feeds": assessment.feeds,
        "exceptions": exceptions,
        "flagged_total": flagged_total,
        "timelines": timelines,
        "settings": settings,
        "weights": WEIGHTS,
        "as_of": as_of,
    }
    write_text(out / "index.html", env.get_template("visibility/index.html").render(**context))
    write_text(out / "method.html", env.get_template("visibility/method.html").render(**context))
    mapping = (root / "docs" / "visibility-mapping.md").read_text(encoding="utf-8")
    write_text(out / "visibility-mapping.md", mapping)
