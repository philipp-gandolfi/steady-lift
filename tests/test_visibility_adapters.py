"""Every input format yields the same normalized events; bad rows are kept with a reason."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from steady_lift.visibility.config import load_settings
from steady_lift.visibility.generator import FILES, ReplaySpec, write_batch
from steady_lift.visibility.pipeline import ingest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def settings():
    return load_settings(ROOT)


@pytest.fixture(scope="module")
def batch_dir(tmp_path_factory):
    folder = tmp_path_factory.mktemp("synthetic")
    write_batch(folder, ReplaySpec(shipments=60, seed=3))
    return folder


def run(path, settings, **options):
    sink = io.StringIO()
    batch = ingest(path, settings, ROOT, sink, **options)
    events = [json.loads(line) for line in sink.getvalue().splitlines()]
    return batch, events


def comparable(events):
    keep = (
        "shipment_ref",
        "event_type",
        "event_time",
        "event_time_type",
        "received_at",
        "location_code",
        "container_no",
        "awb_no",
        "bl_no",
        "tcn",
        "issues",
        "feed",
        "row",
    )
    return [{key: event[key] for key in keep} for event in events]


def test_generic_csv_json_and_tms_export_agree(batch_dir, settings):
    results = {fmt: run(batch_dir / FILES[fmt], settings) for fmt in ("csv", "json", "tms")}
    formats = {fmt: batch.fmt for fmt, (batch, _) in results.items()}
    assert formats == {"csv": "csv", "json": "json", "tms": "tms"}
    reference = comparable(results["csv"][1])
    assert reference and all(comparable(events) == reference for _, events in results.values())
    rejected = {
        fmt: [(r.row, r.reason) for r in batch.rejections] for fmt, (batch, _) in results.items()
    }
    assert rejected["csv"] == rejected["json"] == rejected["tms"]


def test_dcsa_events_map_to_the_event_model(batch_dir, settings):
    batch, events = run(batch_dir / FILES["dcsa"], settings, feed="carrier-dcsa")
    assert batch.fmt == "dcsa" and events
    assert {e["feed"] for e in events} == {"carrier-dcsa"}
    assert {e["event_type"] for e in events} <= {
        "booked",
        "gate_in",
        "loaded",
        "departed",
        "arrived",
        "discharged",
    }
    loaded = next(e for e in events if e["event_type"] == "loaded")
    assert loaded["container_no"].startswith("ZZZU") and loaded["location_code"] == "USSAV"
    assert loaded["bl_no"].startswith("DEMO-BL-")
    booked = next(e for e in events if e["event_type"] == "booked")
    assert booked["location_code"] is None and "missing_location" not in booked["issues"]


def test_dcsa_codes_outside_the_model_are_counted_not_rejected(tmp_path, settings):
    events = [
        {
            "eventType": "EQUIPMENT",
            "equipmentEventTypeCode": "GTOT",
            "eventClassifierCode": "ACT",
            "eventDateTime": "2026-11-30T10:00:00Z",
            "eventCreatedDateTime": "2026-11-30T10:05:00Z",
            "equipmentReference": "CSQU3054383",
        },
        {
            "eventType": "TRANSPORT",
            "transportEventTypeCode": "ARRI",
            "eventClassifierCode": "PLN",
            "eventDateTime": "2026-12-02T10:00:00+01:00",
            "eventCreatedDateTime": "2026-11-30T10:05:00Z",
            "documentReferences": [
                {"documentReferenceType": "BKG", "documentReferenceValue": "B1"}
            ],
            "transportCall": {"location": {"UNLocationCode": "DEBRV"}},
        },
    ]
    path = tmp_path / "events.json"
    path.write_text(json.dumps({"events": events}))
    batch, normalized = run(path, settings)
    assert batch.outside_model == 1 and not batch.rejections
    (arrival,) = normalized
    assert arrival["event_time_type"] == "planned" and arrival["location_code"] == "DEBRV"
    assert arrival["shipment_ref"] == "B1"


def test_unreadable_rows_are_kept_with_their_reason(tmp_path, settings):
    header = (
        "shipment_ref,mode,event_code_src,event_time,event_time_type,received_at,location_code\n"
    )
    rows = [
        "S1,sea,booked,2026-11-30T07:00:00-05:00,actual,2026-11-30T12:05:00Z,USSAV",
        ",sea,booked,2026-11-30T07:00:00-05:00,actual,2026-11-30T12:05:00Z,USSAV",
        "S2,rail,booked,2026-11-30T07:00:00-05:00,actual,2026-11-30T12:05:00Z,USSAV",
        "S3,sea,teleported,2026-11-30T07:00:00-05:00,actual,2026-11-30T12:05:00Z,USSAV",
        "S4,sea,booked,2026-11-30T07:00:00-05:00,rumoured,2026-11-30T12:05:00Z,USSAV",
        "S5,sea,booked,2026-11-30T07:00:00,actual,2026-11-30T12:05:00Z,USSAV",
        "S6,sea,booked,2026-11-30T07:00:00-05:00,actual,yesterday,USSAV",
        "S7,sea,booked,2026-11-30T07:00:00-05:00,actual,2026-11-30T12:05:00Z,USSAV,extra",
        "S8,sea,Gate In,2026-11-30T07:00:00-05:00,actual,2026-11-30T12:05:00Z,ZZZZZ",
        "S9,sea,Departure,2026-11-30T07:00:00-05:00,actual,2026-11-30T11:05:00Z,USSAV",
        "S10,sea,booked,2026-11-30T07:00:00-05:00,actual,2026-11-30T12:05:00Z," + "X" * 130,
    ]
    path = tmp_path / "feed.csv"
    path.write_text(header + "\n".join(rows) + "\n")
    batch, events = run(path, settings)
    reasons = {r.row: r.reason for r in batch.rejections}
    assert reasons == {
        2: "missing_shipment_ref",
        3: "invalid_mode",
        4: "unknown_event_code",
        5: "invalid_time_type",
        6: "invalid_event_time",
        7: "invalid_received_at",
        8: "malformed_record",
        11: "field_too_long",
    }
    by_ref = {e["shipment_ref"]: e for e in events}
    assert by_ref["S8"]["event_type"] == "gate_in" and by_ref["S8"]["issues"] == [
        "unknown_location"
    ]
    assert by_ref["S9"]["event_type"] == "departed" and by_ref["S9"]["issues"] == [
        "negative_latency"
    ]
    assert {e["feed"] for e in events} == {"feed"}


def test_missing_columns_and_unknown_formats_are_refused(tmp_path, settings):
    path = tmp_path / "feed.csv"
    path.write_text("shipment_ref,mode\nS1,sea\n")
    with pytest.raises(ValueError, match="missing columns"):
        run(path, settings)
    other = tmp_path / "notes.csv"
    other.write_text("a,b\n1,2\n")
    with pytest.raises(ValueError, match="unknown format"):
        run(other, settings)
    array = tmp_path / "feed.json"
    array.write_text('{"rows": []}')
    with pytest.raises(ValueError, match="JSON array"):
        run(array, settings)


def test_json_lines_and_malformed_records(tmp_path, settings):
    good = {
        "shipment_ref": "S1",
        "mode": "air",
        "event_code_src": "booked",
        "event_time": "2026-11-30T07:00:00-05:00",
        "event_time_type": "actual",
        "received_at": "2026-11-30T12:05:00Z",
        "awb_no": "777-12345675",
    }
    lines = [
        json.dumps(good),
        "{not json",
        json.dumps([1, 2]),
        json.dumps({**good, "mode": {"x": 1}}),
    ]
    path = tmp_path / "feed.jsonl"
    path.write_text("\n".join(lines) + "\n")
    batch, events = run(path, settings)
    assert len(events) == 1 and events[0]["awb_no"] == "777-12345675"
    assert [r.reason for r in batch.rejections] == ["malformed_record"] * 3
