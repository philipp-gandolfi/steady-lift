"""Quality of a milestone feed, measured only from the data it contains.

A milestone is due at a cutoff when a later milestone of the same shipment has an actual report
(missing if it has none), or when its own latest estimate is more than eta_grace_hours in the past
(overdue). A shipment shows no update after threshold (flag gone_dark)
when it is unfinished and nothing has been heard since the later of its last actual report and the
expected time of its next milestone, for at least gone_dark_hours.
Formulas and examples: docs/visibility-mapping.md.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from statistics import median
from typing import Any

from .config import Settings
from .model import FLAGS, INVALID_IDENTIFIER, ISSUE_BIT, LOCATION_ISSUES

HOUR = 3600.0
REF_BIT = {"container_no": 1, "bl_no": 2, "awb_no": 4}
NEGATIVE = ISSUE_BIT["negative_latency"]
ACTUAL = "actual"


@dataclass(slots=True)
class ShipmentLog:
    """Everything the measures need about one shipment, kept compact for large batches.

    records: (received, happened, event_type, time_type, issues, tcn, reference bits)
    rejected: (received or None, reason, row)
    """

    feed: str
    ref: str
    mode: str
    fmt: str
    records: list[tuple[float, float, str, str, int, str | None, int]] = field(default_factory=list)
    rejected: list[tuple[float | None, str, int]] = field(default_factory=list)


@dataclass(slots=True)
class Observation:
    """One shipment as seen at one cutoff."""

    due: int
    observed: int
    missing: list[str]
    overdue: list[str]
    latencies: list[float]
    on_time: int
    pairs: int
    order_errors: int
    rows: int
    valid_rows: int
    rejected_rows: int
    invalid_identifier_rows: int
    location_issue_rows: int
    negative_latency_rows: int
    missing_tcn_rows: int
    missing_references: list[str]
    conflicting_tcn: bool
    exceptions: int
    delivered: bool
    gone_dark: bool
    last_actual: float | None
    silent_hours: float | None
    hours_since_report: float
    flags: list[str]


def observe(log: ShipmentLog, cutoff: float, settings: Settings) -> Observation | None:
    """Measure one shipment with the rows received by the cutoff. None if nothing arrived yet."""
    records = [r for r in log.records if r[0] <= cutoff]
    rejected = [r for r in log.rejected if r[0] is None or r[0] <= cutoff]
    if not records and not rejected:
        return None
    sequence = settings.model.sequence(log.mode, log.fmt)
    position = {kind: index for index, kind in enumerate(sequence)}
    earliest: dict[str, float] = {}
    estimates: dict[str, tuple[float, float]] = {}
    latencies: list[float] = []
    last_actual: float | None = None
    exceptions = negative = invalid_ids = location_issues = 0
    tcns: set[str] = set()
    references = 0
    for received, happened, kind, time_type, issues, tcn, refs in records:
        references |= refs
        if tcn:
            tcns.add(tcn)
        if issues & INVALID_IDENTIFIER:
            invalid_ids += 1
        if issues & LOCATION_ISSUES:
            location_issues += 1
        if kind == "exception":
            exceptions += 1
        if time_type == ACTUAL:
            if issues & NEGATIVE:
                negative += 1
                continue
            latencies.append((received - happened) / HOUR)
            last_actual = received if last_actual is None else max(last_actual, received)
            if kind in position and (kind not in earliest or happened < earliest[kind]):
                earliest[kind] = happened
        elif kind in position:
            previous = estimates.get(kind)
            if previous is None or received >= previous[0]:
                estimates[kind] = (received, happened)

    reached = max((position[kind] for kind in earliest), default=-1)
    pending = {
        kind: when
        for kind, (_, when) in estimates.items()
        if position[kind] > reached and kind not in earliest
    }
    grace = settings.eta_grace_hours * HOUR
    overdue = [kind for kind in sequence if kind in pending and pending[kind] + grace <= cutoff]
    due_set = set(sequence[: reached + 1]) | set(overdue)
    due = [kind for kind in sequence if kind in due_set]
    missing = [kind for kind in due if kind not in earliest]
    times = [earliest[kind] for kind in sequence if kind in earliest]
    order_errors = sum(a > b for a, b in zip(times, times[1:], strict=False))
    delivered = sequence[-1] in earliest

    seen = [r[0] for r in records] + [r[0] for r in rejected if r[0] is not None]
    last_news = last_actual if last_actual is not None else min(seen, default=cutoff)
    anchor = max([last_news, *pending.values()])
    silent = (cutoff - anchor) / HOUR
    gone_dark = not delivered and silent >= settings.gone_dark_hours

    missing_tcn = 0
    valid = 0
    for _, _, _, _, issues, tcn, _ in records:
        lacks_tcn = bool(tcns) and tcn is None and not issues & ISSUE_BIT["invalid_tcn"]
        missing_tcn += lacks_tcn
        valid += not issues and not lacks_tcn
    required = settings.model.references[log.mode] if log.fmt != "dcsa" else ["container_no"]
    missing_refs = [name for name in required if records and not references & REF_BIT[name]]
    on_time = sum(hours <= settings.on_time_hours for hours in latencies)

    present = {
        "gone_dark": gone_dark,
        "overdue_milestone": bool(overdue),
        "reported_exception": bool(exceptions),
        "missing_milestone": len(missing) > len(overdue),
        "sequence_error": bool(order_errors),
        "negative_latency": bool(negative),
        "conflicting_tcn": len(tcns) > 1,
        "invalid_identifier": bool(invalid_ids),
        "missing_reference": bool(missing_refs or missing_tcn),
        "location_issue": bool(location_issues),
        "late_receipt": on_time < len(latencies),
        "rejected_rows": bool(rejected),
    }
    return Observation(
        due=len(due),
        observed=len(due) - len(missing),
        missing=[kind for kind in missing if kind not in overdue],
        overdue=overdue,
        latencies=latencies,
        on_time=on_time,
        pairs=max(len(times) - 1, 0),
        order_errors=order_errors,
        rows=len(records) + len(rejected),
        valid_rows=valid,
        rejected_rows=len(rejected),
        invalid_identifier_rows=invalid_ids,
        location_issue_rows=location_issues,
        negative_latency_rows=negative,
        missing_tcn_rows=missing_tcn,
        missing_references=missing_refs,
        conflicting_tcn=len(tcns) > 1,
        exceptions=exceptions,
        delivered=delivered,
        gone_dark=gone_dark,
        last_actual=last_actual,
        silent_hours=silent if not delivered else None,
        hours_since_report=(cutoff - last_news) / HOUR,
        flags=[flag for flag in FLAGS if present[flag]],
    )


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _round(value: float | None, digits: int = 6) -> float | None:
    return None if value is None else round(value, digits)


def nearest_rank(values: list[float], share: float) -> float | None:
    """Nearest-rank percentile of sorted values: the value at rank ceil(share * n)."""
    if not values:
        return None
    return values[max(math.ceil(share * len(values)) - 1, 0)]


def measure(
    observations: Iterable[Observation], settings: Settings, loose_rejects: int = 0
) -> dict[str, Any]:
    """Pool shipment observations into feed measures and the feed quality index.

    loose_rejects counts unreadable rows that could not be tied to a shipment.
    """
    totals = dict.fromkeys(
        (
            "shipments",
            "rows",
            "valid_rows",
            "rejected_rows",
            "due_milestones",
            "observed_due_milestones",
            "on_time_rows",
            "comparable_pairs",
            "order_errors",
            "invalid_identifier_rows",
            "location_issue_rows",
            "negative_latency_rows",
            "missing_reference_shipments",
            "reported_exceptions",
            "gone_dark_shipments",
            "overdue_shipments",
            "delivered_shipments",
            "flagged_shipments",
        ),
        0,
    )
    latencies: list[float] = []
    for item in observations:
        totals["shipments"] += 1
        totals["rows"] += item.rows
        totals["valid_rows"] += item.valid_rows
        totals["rejected_rows"] += item.rejected_rows
        totals["due_milestones"] += item.due
        totals["observed_due_milestones"] += item.observed
        totals["on_time_rows"] += item.on_time
        totals["comparable_pairs"] += item.pairs
        totals["order_errors"] += item.order_errors
        totals["invalid_identifier_rows"] += item.invalid_identifier_rows
        totals["location_issue_rows"] += item.location_issue_rows
        totals["negative_latency_rows"] += item.negative_latency_rows
        totals["missing_reference_shipments"] += "missing_reference" in item.flags
        totals["reported_exceptions"] += item.exceptions
        totals["gone_dark_shipments"] += item.gone_dark
        totals["overdue_shipments"] += bool(item.overdue)
        totals["delivered_shipments"] += item.delivered
        totals["flagged_shipments"] += bool(item.flags)
        latencies.extend(item.latencies)
    totals["rows"] += loose_rejects
    totals["rejected_rows"] += loose_rejects
    latencies.sort()
    components = {
        "completeness": _ratio(totals["observed_due_milestones"], totals["due_milestones"]),
        "timeliness": _ratio(totals["on_time_rows"], len(latencies)),
        "consistency": _ratio(
            totals["comparable_pairs"] - totals["order_errors"], totals["comparable_pairs"]
        ),
        "validity": _ratio(totals["valid_rows"], totals["rows"]),
    }
    readiness = None
    if all(value is not None for value in components.values()):
        readiness = round(
            100 * sum(value * settings.weights[name] for name, value in components.items()), 2
        )
    band, sentence = settings.thresholds.band("readiness", readiness)
    return {
        **totals,
        **{name: _round(value) for name, value in components.items()},
        "latency_samples": len(latencies),
        "median_latency_hours": _round(median(latencies) if latencies else None, 3),
        "p90_latency_hours": _round(nearest_rank(latencies, 0.90), 3),
        "readiness": readiness,
        "readiness_band": band,
        "readiness_rationale": sentence,
    }
