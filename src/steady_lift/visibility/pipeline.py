"""Read a milestone feed, normalize it, and measure it at the report cutoff and earlier days."""

from __future__ import annotations

import hashlib
import json
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

from steady_lift.core.provenance import Source
from steady_lift.core.schema import EntityRef, Finding, Indicator

from .adapters import open_source
from .checks import utc_text
from .config import Settings
from .locations import read_reference
from .model import FLAGS, Event, Rejection, issue_names
from .normalize import Normalizer, Outside
from .quality import Observation, ShipmentLog, measure, observe

DAY = 86400.0


def stamp(seconds: float) -> str:
    """UTC text of an epoch time."""
    return utc_text(datetime.fromtimestamp(seconds, UTC))


def event_line(event: Event) -> str:
    """One line of events_normalized.jsonl, with sorted keys."""
    record = {
        "awb_no": event.awb_no,
        "bl_no": event.bl_no,
        "carrier": event.carrier or None,
        "container_no": event.container_no,
        "event_code_src": event.event_code_src,
        "event_time": utc_text(event.event_time),
        "event_time_type": event.time_type,
        "event_type": event.event_type,
        "feed": event.feed,
        "issues": issue_names(event.issues),
        "location_code": event.location_code,
        "mode": event.mode,
        "received_at": utc_text(event.received_at),
        "row": event.row,
        "shipment_ref": event.shipment_ref,
        "tcn": event.tcn,
    }
    return json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n"


@dataclass
class Batch:
    """The normalized input: shipment logs plus counts for the record of the run."""

    file_name: str
    fmt: str
    sha256: str
    size_bytes: int
    rows: int = 0
    events: int = 0
    outside_model: int = 0
    logs: dict[tuple[str, str], ShipmentLog] = field(default_factory=dict)
    loose: dict[str, list[tuple[float | None, str, int]]] = field(
        default_factory=lambda: defaultdict(list)
    )
    rejections: list[Rejection] = field(default_factory=list)
    first_received: float | None = None
    last_received: float | None = None


def file_digest(path: Path) -> tuple[str, int]:
    """SHA-256 and size of the input, recorded so a reader can match the report to its file."""
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
            size += len(block)
    return digest.hexdigest(), size


def ingest(
    path: Path,
    settings: Settings,
    root: Path,
    events_out: IO[str],
    *,
    fmt: str | None = None,
    feed: str | None = None,
) -> Batch:
    """Normalize every row, write accepted events as JSON lines and keep compact shipment logs."""
    model = settings.model
    fmt, source = open_source(path, model, fmt)
    digest, size = file_digest(path)
    locations = read_reference(root / "data" / "reference" / "unlocode_extract.csv")
    normalizer = Normalizer(model, locations, feed or path.stem)
    batch = Batch(file_name=path.name, fmt=fmt, sha256=digest, size_bytes=size)
    intern = sys.intern
    for number, row in source.iter_events():
        batch.rows += 1
        result = normalizer(number, row)
        if isinstance(result, Outside):
            batch.outside_model += 1
            continue
        if isinstance(result, Rejection):
            batch.rejections.append(result)
            received = result.received_at.timestamp() if result.received_at else None
            entry = (received, result.reason, result.row)
            if result.shipment_ref:
                key = (result.feed, result.shipment_ref)
                if key not in batch.logs:
                    mode = row.get("mode") or "sea"
                    batch.logs[key] = ShipmentLog(result.feed, result.shipment_ref, mode, fmt)
                batch.logs[key].rejected.append(entry)
            else:
                batch.loose[result.feed].append(entry)
            if received is not None:
                _span(batch, received)
            continue
        events_out.write(event_line(result))
        batch.events += 1
        key = (result.feed, result.shipment_ref)
        log = batch.logs.get(key)
        if log is None:
            log = batch.logs[key] = ShipmentLog(result.feed, result.shipment_ref, result.mode, fmt)
        received = result.received_at.timestamp()
        log.records.append(
            (
                received,
                result.event_time.timestamp(),
                intern(result.event_type),
                intern(result.time_type),
                result.issues,
                result.tcn,
                result.refs,
            )
        )
        _span(batch, received)
    return batch


def _span(batch: Batch, received: float) -> None:
    if batch.first_received is None or received < batch.first_received:
        batch.first_received = received
    if batch.last_received is None or received > batch.last_received:
        batch.last_received = received


@dataclass
class Assessment:
    """Measures per feed and shipment at the cutoff, and the trend at earlier cutoffs."""

    as_of: float
    cutoffs: list[float]
    feeds: list[dict[str, Any]]
    shipments: list[dict[str, Any]]
    findings: list[Finding]


def _shipment(log: ShipmentLog, item: Observation) -> dict[str, Any]:
    return {
        "feed": log.feed,
        "shipment_ref": log.ref,
        "mode": log.mode,
        "state": "gone_dark"
        if item.gone_dark
        else "delivered"
        if item.delivered
        else "in_progress",
        "flags": item.flags,
        "missing_milestones": item.missing,
        "overdue_milestones": item.overdue,
        "missing_references": item.missing_references + (["tcn"] if item.missing_tcn_rows else []),
        "last_actual_report": stamp(item.last_actual) if item.last_actual is not None else None,
        "hours_since_last_report": round(item.hours_since_report, 1),
        "rows": item.rows,
        "valid_rows": item.valid_rows,
        "rejected_rows": item.rejected_rows,
        "due_milestones": item.due,
        "observed_due_milestones": item.observed,
        "latency_samples": len(item.latencies),
        "on_time_rows": item.on_time,
        "order_errors": item.order_errors,
        "reported_exceptions": item.exceptions,
    }


def _finding(
    feed: str, metrics: dict[str, Any], as_of: str, source: Source, modes: list[str]
) -> Finding:
    common = {"period": f"as of {as_of}", "sources": [source]}
    rows = [
        (
            "readiness",
            "Feed quality index",
            metrics["readiness"],
            "pct",
            metrics["readiness_band"],
            metrics["readiness_rationale"],
        ),
        (
            "completeness",
            "Due milestones reported",
            metrics["completeness"],
            "ratio",
            "n/a",
            "Share of due milestones with an actual report.",
        ),
        (
            "timeliness",
            "Reports on time",
            metrics["timeliness"],
            "ratio",
            "n/a",
            "Share of actual reports received within the on-time limit.",
        ),
        (
            "consistency",
            "Milestones in order",
            metrics["consistency"],
            "ratio",
            "n/a",
            "Share of consecutive reported milestones in chronological order.",
        ),
        (
            "validity",
            "Valid rows",
            metrics["validity"],
            "ratio",
            "n/a",
            "Share of received rows that pass identifier, location and clock checks.",
        ),
        (
            "median_latency",
            "Median event-to-report delay",
            metrics["median_latency_hours"],
            "hours",
            "n/a",
            "Hours from event to report, actual milestones only.",
        ),
        (
            "p90_latency",
            "90th percentile event-to-report delay",
            metrics["p90_latency_hours"],
            "hours",
            "n/a",
            "Nine in ten actual reports arrive within this many hours.",
        ),
        (
            "gone_dark",
            "Shipments with no update after threshold",
            metrics["gone_dark_shipments"],
            "count",
            "n/a",
            "Unfinished shipments without news beyond the configured limit.",
        ),
    ]
    indicators = [
        Indicator(
            key=key,
            label=label,
            value=value,
            unit=unit,
            band=band if value is not None else "n/a",
            rationale=why,
            **common,
        )
        for key, label, value, unit, band, why in rows
    ]
    flags = [mode for mode in modes]
    if metrics["gone_dark_shipments"]:
        flags.append("gone_dark")
    return Finding(
        entity=EntityRef(name=feed),
        indicators=indicators,
        flags=flags,
        coverage=sum(item.value is not None for item in indicators) / len(indicators),
        generated_at=as_of,
    )


def assess(batch: Batch, as_of: float, settings: Settings, source: Source) -> Assessment:
    """Measure each feed at the cutoff and at one cutoff per day back for the trend."""
    days = settings.model.trend_days
    cutoffs = [as_of - DAY * back for back in range(days, -1, -1)]
    by_feed: dict[str, list[ShipmentLog]] = defaultdict(list)
    for log in batch.logs.values():
        by_feed[log.feed].append(log)
    for feed in batch.loose:
        by_feed.setdefault(feed, [])
    feeds, shipments, findings = [], [], []
    as_of_text = stamp(as_of)
    for feed in sorted(by_feed):
        logs = sorted(by_feed[feed], key=lambda log: log.ref)
        trend = []
        current: list[tuple[ShipmentLog, Observation]] = []
        for cutoff in cutoffs:
            seen = [(log, observe(log, cutoff, settings)) for log in logs]
            seen = [(log, item) for log, item in seen if item is not None]
            loose = sum(1 for r in batch.loose.get(feed, []) if r[0] is None or r[0] <= cutoff)
            metrics = measure((item for _, item in seen), settings, loose)
            trend.append(
                {
                    "cutoff": stamp(cutoff),
                    "shipments": metrics["shipments"],
                    "completeness": metrics["completeness"],
                    "readiness": metrics["readiness"],
                    "readiness_band": metrics["readiness_band"],
                }
            )
            if cutoff == as_of:
                current, final = seen, metrics
        modes = sorted({log.mode for log in logs})
        flag_counts = {flag: 0 for flag in FLAGS}
        for _, item in current:
            for flag in item.flags:
                flag_counts[flag] += 1
        feeds.append(
            {
                "feed": feed,
                "modes": modes,
                "metrics": final,
                "flag_counts": flag_counts,
                "trend": trend,
            }
        )
        shipments.extend(_shipment(log, item) for log, item in current)
        findings.append(_finding(feed, final, as_of_text, source, modes))
    return Assessment(as_of, cutoffs, feeds, shipments, findings)


def ranked_exceptions(shipments: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """Flagged shipments, most urgent first: by first flag, open before delivered, then the
    longest time since the last report."""
    order = {flag: index for index, flag in enumerate(FLAGS)}
    flagged = [item for item in shipments if item["flags"]]
    flagged.sort(
        key=lambda item: (
            order[item["flags"][0]],
            item["state"] == "delivered",
            -item["hours_since_last_report"],
            item["feed"],
            item["shipment_ref"],
        )
    )
    return flagged[:limit]
