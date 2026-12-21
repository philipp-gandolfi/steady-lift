"""Rules of the quality monitor on small, hand-built shipments."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from steady_lift.visibility.config import load_settings
from steady_lift.visibility.model import ISSUE_BIT
from steady_lift.visibility.quality import ShipmentLog, measure, nearest_rank, observe

H = 3600.0
T0 = datetime(2026, 11, 1, tzinfo=UTC).timestamp()
SEA_REFS = 1 | 2  # container and bill of lading supplied


@pytest.fixture(scope="module")
def settings(root):
    return load_settings(root)


@pytest.fixture(scope="module")
def root():
    from pathlib import Path

    return Path(__file__).resolve().parents[1]


def log(*records, mode="sea", fmt="csv", rejected=()):
    item = ShipmentLog("feed", "S1", mode, fmt)
    for kind, happened_h, received_h, *rest in records:
        time_type = rest[0] if rest else "actual"
        issues = rest[1] if len(rest) > 1 else 0
        tcn = rest[2] if len(rest) > 2 else None
        refs = rest[3] if len(rest) > 3 else SEA_REFS
        item.records.append(
            (T0 + received_h * H, T0 + happened_h * H, kind, time_type, issues, tcn, refs)
        )
    item.rejected.extend(rejected)
    return item


def at(hours):
    return T0 + hours * H


def test_a_later_actual_report_makes_earlier_milestones_due(settings):
    ship = log(("booked", 0, 1), ("loaded", 96, 98))
    seen = observe(ship, at(100), settings)
    assert (seen.due, seen.observed, seen.missing) == (3, 2, ["gate_in"])
    assert "missing_milestone" in seen.flags and not seen.overdue


def test_a_passed_estimate_makes_the_milestone_overdue_without_judging_the_gap(settings):
    ship = log(("booked", 0, 1), ("departed", 108, 2, "estimated"))
    assert observe(ship, at(131), settings).overdue == []
    seen = observe(ship, at(133), settings)
    assert seen.overdue == ["departed"]
    assert seen.missing == []  # gate in and loading are not yet judged
    assert (seen.due, seen.observed) == (2, 1)
    assert seen.flags == ["overdue_milestone"]


def test_a_revised_estimate_replaces_the_earlier_one(settings):
    ship = log(
        ("booked", 0, 1),
        ("departed", 108, 2, "estimated"),
        ("departed", 200, 120, "estimated"),
    )
    assert observe(ship, at(150), settings).overdue == []


def test_gone_dark_counts_from_the_expected_next_milestone(settings):
    # Departed at 108; the carrier expects arrival at 372. Silence before then is normal.
    ship = log(("booked", 0, 1), ("departed", 108, 110), ("arrived", 372, 111, "estimated"))
    assert not observe(ship, at(300), settings).gone_dark
    assert not observe(ship, at(372 + 47), settings).gone_dark
    seen = observe(ship, at(372 + 48), settings)
    assert seen.gone_dark and seen.flags[:2] == ["gone_dark", "overdue_milestone"]
    assert seen.silent_hours == pytest.approx(48)


def test_without_any_estimate_silence_counts_from_the_last_report(settings):
    ship = log(("booked", 0, 1), ("gate_in", 48, 49))
    assert not observe(ship, at(96), settings).gone_dark
    assert observe(ship, at(97), settings).gone_dark


def test_delivery_ends_the_shipment(settings):
    sequence = settings.model.milestones["air"]
    ship = log(*[(kind, i * 5, i * 5 + 1) for i, kind in enumerate(sequence)], mode="air")
    seen = observe(ship, at(500), settings)
    assert seen.delivered and not seen.gone_dark and seen.silent_hours is None


def test_latency_timeliness_and_negative_reports(settings):
    ship = log(
        ("booked", 0, 2),
        ("gate_in", 48, 70),  # 22 hours late
        ("loaded", 96, 95, "actual", ISSUE_BIT["negative_latency"]),
    )
    seen = observe(ship, at(120), settings)
    assert seen.latencies == [2.0, 22.0]
    assert seen.on_time == 1 and "late_receipt" in seen.flags
    assert seen.negative_latency_rows == 1 and "negative_latency" in seen.flags
    # The untrusted loading report does not count, so nothing after gate in is due yet.
    assert seen.due == 2


def test_order_errors_compare_consecutive_milestones(settings):
    ship = log(("booked", 0, 1), ("loaded", 96, 97), ("departed", 95, 99))
    seen = observe(ship, at(100), settings)
    assert (seen.pairs, seen.order_errors) == (2, 1)
    assert "sequence_error" in seen.flags


def test_references_and_tcn_consistency(settings):
    tcn, other = "ZZ00056330000050X", "ZZ00066330000060X"
    ship = log(
        ("booked", 0, 1, "actual", 0, tcn, 1),
        ("gate_in", 48, 49, "actual", 0, None, 1),
        ("loaded", 96, 97, "actual", 0, other, 1),
    )
    seen = observe(ship, at(100), settings)
    assert seen.missing_references == ["bl_no"]
    assert seen.missing_tcn_rows == 1 and seen.conflicting_tcn
    assert {"missing_reference", "conflicting_tcn"} <= set(seen.flags)
    assert seen.valid_rows == 2  # the row without its TCN is not valid


def test_rejected_rows_count_against_validity(settings):
    ship = log(("booked", 0, 1), rejected=[(T0 + 2 * H, "invalid_event_time", 7)])
    seen = observe(ship, at(10), settings)
    assert (seen.rows, seen.valid_rows, seen.rejected_rows) == (2, 1, 1)
    assert "rejected_rows" in seen.flags


def test_rows_received_after_the_cutoff_are_invisible(settings):
    ship = log(("booked", 0, 50))
    assert observe(ship, at(49), settings) is None


def test_feed_measures_and_readiness(settings):
    good = log(("booked", 0, 1), ("gate_in", 48, 49), ("loaded", 96, 97))
    seen = [observe(good, at(100), settings)]
    metrics = measure(seen, settings)
    assert metrics["completeness"] == 1.0 and metrics["timeliness"] == 1.0
    assert metrics["readiness"] == 100.0 and metrics["readiness_band"] == "green"
    with_rejects = measure(seen, settings, loose_rejects=3)
    assert with_rejects["validity"] == 0.5
    assert with_rejects["readiness"] == pytest.approx(90.0)
    assert with_rejects["readiness_rationale"].startswith("Within threshold: 90 is at or above 90")
    assert measure([], settings)["readiness"] is None


def test_nearest_rank_percentile():
    values = [float(v) for v in range(1, 11)]
    assert nearest_rank(values, 0.9) == 9.0
    assert nearest_rank([4.0], 0.9) == 4.0
    assert nearest_rank([], 0.9) is None
