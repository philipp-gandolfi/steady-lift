"""Synthetic milestone feeds for the demonstration, the tests and the load measurement.

The generator writes the same fictional journeys in four formats, plus an answer key that lists
the defects it planted in each shipment and the flags they must cause. The quality monitor never
reads the answer key; the tests compare its findings with it.
"""

from __future__ import annotations

import csv
import io
import json
import random
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import IO, Any

from pydantic import BaseModel, ConfigDict, Field

from .checks import container_digit, utc_text
from .model import FIELDS

AS_OF = datetime(2026, 11, 30, 12, tzinfo=UTC)
# The answer key assumes the default limits in config/thresholds.yaml (on time within 12 hours).
LATE_HOURS = 12.0
MAX_SHIPMENTS = 500_000
METADATA = "synthetic_replay.json"
ANSWER_KEY = "synthetic_answer_key.json"
FILES = {
    "csv": "synthetic_milestones.csv",
    "json": "synthetic_milestones.json",
    "tms": "synthetic_milestone_export.csv",
    "dcsa": "synthetic_dcsa_events.json",
}
ORIGIN_ZONE = timezone(timedelta(hours=-5), "US Eastern")
DESTINATION_ZONE = timezone(timedelta(hours=1), "Central European")
SCHEDULES = {
    "sea": {
        "booked": 0,
        "gate_in": 48,
        "loaded": 96,
        "departed": 108,
        "arrived": 372,
        "discharged": 384,
        "customs_released": 408,
        "out_for_delivery": 432,
        "delivered": 456,
    },
    "air": {
        "booked": 0,
        "loaded": 20,
        "departed": 24,
        "arrived": 33,
        "customs_released": 45,
        "out_for_delivery": 52,
        "delivered": 60,
    },
}
AT_ORIGIN = {"booked", "gate_in", "loaded", "departed", "exception"}
LANES = {
    "sea": (("USSAV", "DEBRV"), ("USSAV", "NLRTM")),
    "air": (("USNYC", "DEFRA"), ("USNYC", "NLAMS")),
}
CARRIERS = {"sea": "Example Ocean Lines LLC", "air": "Example Air Cargo Inc."}
FEEDS = {"sea": "example-ocean", "air": "example-air"}
TMS_LABELS = {
    "booked": "Booking Confirmed",
    "gate_in": "Terminal Gate In",
    "loaded": "Loaded",
    "departed": "Departure",
    "arrived": "Arrival",
    "discharged": "Discharged",
    "customs_released": "Customs Release",
    "out_for_delivery": "Out for Delivery",
    "delivered": "Proof of Delivery",
    "exception": "Exception Reported",
}
TMS_COLUMNS = {
    "shipment_ref": "Job Reference",
    "tcn": "TCN",
    "mode": "Transport Mode",
    "event_code_src": "Milestone",
    "event_time": "Milestone Time",
    "event_time_type": "Time Status",
    "location_code": "Location",
    "received_at": "Received",
    "container_no": "Container",
    "awb_no": "Air Waybill",
    "bl_no": "Bill of Lading",
    "carrier": "Carrier",
    "source_system": "Feed",
}
DCSA_CODES = {
    "booked": ("SHIPMENT", "shipmentEventTypeCode", "CONF"),
    "gate_in": ("EQUIPMENT", "equipmentEventTypeCode", "GTIN"),
    "loaded": ("EQUIPMENT", "equipmentEventTypeCode", "LOAD"),
    "departed": ("TRANSPORT", "transportEventTypeCode", "DEPA"),
    "arrived": ("TRANSPORT", "transportEventTypeCode", "ARRI"),
    "discharged": ("EQUIPMENT", "equipmentEventTypeCode", "DISC"),
}


class ReplaySpec(BaseModel):
    """The only parameters of a synthetic batch."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    shipments: int = Field(ge=1, le=MAX_SHIPMENTS)
    seed: int = Field(ge=0, le=2**32 - 1)


@dataclass
class Journey:
    """One fictional shipment: its rows and the defects planted in it."""

    index: int
    mode: str
    ref: str
    rows: list[dict[str, str]] = field(default_factory=list)
    defects: list[str] = field(default_factory=list)
    expected: set[str] = field(default_factory=set)


def _local(when: datetime, place: str) -> str:
    zone = ORIGIN_ZONE if place.startswith("US") else DESTINATION_ZONE
    return when.astimezone(zone).isoformat()


def _tcn(index: int, start: datetime, partial: str = "X") -> str:
    """Fictional TCN in the DTR layout: DoDAAC, Julian date, serial, partial and split codes."""
    julian = f"{start.year % 10}{start.timetuple().tm_yday:03d}"
    return f"ZZ{index % 10000:04d}{julian}{index % 100000:05d}{partial}X"


def journey(index: int, rng: random.Random, as_of: datetime = AS_OF) -> Journey:
    """Build one shipment with deterministic defects chosen by its index."""

    def uniform(low: float, high: float) -> float:
        return low + (high - low) * rng.random()

    mode = "sea" if index % 2 else "air"
    ref = f"DEMO-{mode.upper()}-{index:06d}"
    trip = Journey(index, mode, ref)
    schedule = SCHEDULES[mode]
    sequence = list(schedule)
    origin, destination = LANES[mode][(index // 2) % 2]
    stalled = index == 1 or index % 17 == 0
    delayed = not stalled and index % 9 == 0
    revised = delayed and index % 27 == 0
    if stalled:
        # Long enough that even a late loading report is more than two days old.
        age = schedule["departed"] + uniform(100, 160)
    elif delayed:
        age = schedule["arrived"] + uniform(26, 46)
    else:
        age = uniform(0, schedule["delivered"] + 72)
    start = (as_of - timedelta(hours=age)).replace(second=0, microsecond=0)
    body = f"ZZZU{index % 1_000_000:06d}"
    container = f"{body}{container_digit(body)}" if mode == "sea" else ""
    serial = index % 10_000_000
    awb = f"000-{serial:07d}{serial % 7}" if mode == "air" else ""
    bill = f"DEMO-BL-{index:06d}" if mode == "sea" else ""
    tcn = _tcn(index, start) if index % 5 == 0 else ""
    flags = trip.expected

    def emit(
        kind: str,
        when: datetime,
        delay_h: float,
        time_type: str = "actual",
        received: datetime | None = None,
    ) -> dict[str, str] | None:
        received = (received or when + timedelta(hours=delay_h)).replace(microsecond=0)
        if received > as_of:
            return None
        place = origin if kind in AT_ORIGIN else destination
        row = {
            "shipment_ref": ref,
            "tcn": tcn,
            "mode": mode,
            "event_code_src": kind,
            "event_time": _local(when, place),
            "event_time_type": time_type,
            "location_code": place,
            "received_at": utc_text(received),
            "container_no": container,
            "awb_no": awb,
            "bl_no": bill,
            "carrier": CARRIERS[mode],
            "source_system": FEEDS[mode],
        }
        trip.rows.append(row)
        return row

    stop_after = "loaded" if stalled else "departed" if delayed else None
    skipped = "gate_in" if mode == "sea" else "loaded"
    actual: dict[str, dict[str, str]] = {}
    late: dict[str, bool] = {}
    times: dict[str, datetime] = {}
    for kind, offset in schedule.items():
        when = start + timedelta(hours=offset)
        if kind != "booked":
            when += timedelta(minutes=round(uniform(-60, 60)))
        if index % 23 == 0 and kind == "departed" and "loaded" in times:
            when = times["loaded"] - timedelta(hours=1)
        times[kind] = when
        delay = uniform(0.25, 6)
        if index % 7 == 0 and kind == "loaded":
            delay = uniform(13, 30)
        if mode == "sea" and index % 3 == 0:
            # One ocean shipment in three is reported in daily batches: late, but always within
            # the 24-hour estimate grace, so the delay alone never makes a milestone overdue.
            delay = uniform(14, 22)
        if index % 31 == 0 and kind == "booked":
            delay = -1.0
        if not (index % 11 == 0 and kind == skipped):
            row = emit(kind, when, delay)
            if row is not None:
                actual[kind] = row
                late[kind] = delay > LATE_HOURS
        if kind in ("booked", "departed") and kind in actual:
            # The carrier publishes the next expected time with the report: ETD with the
            # booking, ETA with the departure.
            target = "departed" if kind == "booked" else "arrived"
            noticed = when + timedelta(hours=max(delay, 0) + 0.1)
            emit(target, start + timedelta(hours=schedule[target]), 0, "estimated", noticed)
        if kind == "departed" and "departed" in actual:
            if (
                index % 25 == 0
                and not stalled
                and emit("exception", when + timedelta(hours=3), 0.5) is not None
            ):
                trip.defects.append("carrier_exception")
                flags.add("reported_exception")
            if revised:
                eta = as_of + timedelta(hours=uniform(12, 36))
                noticed = start + timedelta(hours=schedule["arrived"] + 2)
                emit("arrived", eta, 0, "estimated", received=noticed)
        if kind == stop_after:
            break
    if not trip.rows:
        return trip

    # Planted defects on rows that exist, and the flags they must raise.
    if stalled:
        emit("exception", times["loaded"] + timedelta(hours=2), 0.5)
        trip.defects.append("stalled_after_loading")
        flags.update({"gone_dark", "overdue_milestone", "reported_exception"})
    if delayed and not revised:
        trip.defects.append("arrival_overdue")
        flags.add("overdue_milestone")
    if revised:
        trip.defects.append("arrival_estimate_revised")
    if index % 11 == 0:
        trip.defects.append(f"{skipped}_not_reported")
    if index % 23 == 0 and {"loaded", "departed"} <= set(actual):
        trip.defects.append("departure_before_loading")
        flags.add("sequence_error")
    if index % 7 == 0 and "loaded" in actual:
        trip.defects.append("late_loading_report")
    if mode == "sea" and index % 3 == 0:
        trip.defects.append("batch_reporting")
    if any(slow for kind, slow in late.items() if kind != "booked" or index % 37):
        flags.add("late_receipt")
    if index % 29 == 0:
        for row in trip.rows:
            row["bl_no" if mode == "sea" else "awb_no"] = ""
        trip.defects.append("reference_missing")
        flags.add("missing_reference")
    unusable: set[str] = set()
    booked = actual.get("booked")
    if booked is not None and index % 37 == 0:
        # Without its offset the booking row cannot be read, so its other defects stay unseen.
        booked["event_time"] = booked["event_time"][:19]
        trip.defects.append("booking_time_without_offset")
        flags.add("rejected_rows")
        unusable.add("booked")
    elif booked is not None:
        key = "container_no" if mode == "sea" else "awb_no"
        if index % 13 == 0 and booked[key]:
            booked[key] = booked[key][:-1] + str((int(booked[key][-1]) + 1) % 10)
            trip.defects.append("check_digit_wrong")
            flags.add("invalid_identifier")
        if index % 31 == 0:
            trip.defects.append("booking_reported_before_it_happened")
            flags.add("negative_latency")
            unusable.add("booked")
    if index % 19 == 0 and "loaded" in actual:
        actual["loaded"]["location_code"] = "ZZZZZ"
        trip.defects.append("unknown_location")
        flags.add("location_issue")
    if tcn:
        if index % 45 == 0 and "loaded" in actual:
            actual["loaded"]["tcn"] = tcn[:15] + "O" + tcn[16]
            trip.defects.append("tcn_malformed")
            flags.add("invalid_identifier")
        if index % 35 == 0 and "departed" in actual:
            actual["departed"]["tcn"] = ""
            trip.defects.append("tcn_missing_on_a_row")
            flags.add("missing_reference")
        if index % 55 == 0 and "arrived" in actual:
            actual["arrived"]["tcn"] = _tcn(index + 1, start)
            trip.defects.append("tcn_conflict")
            flags.add("conflicting_tcn")
    # A milestone before the furthest usable actual report that has no usable report itself.
    usable = [kind for kind in sequence if kind in actual and kind not in unusable]
    if usable:
        furthest = sequence.index(usable[-1])
        if any(kind not in usable for kind in sequence[:furthest]):
            flags.add("missing_milestone")
    return trip


def journeys(spec: ReplaySpec, as_of: datetime = AS_OF) -> Iterator[Journey]:
    """All journeys of a batch, in index order."""
    rng = random.Random(spec.seed)
    for index in range(1, spec.shipments + 1):
        yield journey(index, rng, as_of)


class _Writer:
    """Streams the four formats so large batches never sit in memory."""

    def __init__(self, folder: Path, formats: tuple[str, ...]) -> None:
        self.formats = formats
        self.handles: dict[str, IO[str]] = {}
        for fmt in formats:
            self.handles[fmt] = (folder / FILES[fmt]).open("w", encoding="utf-8", newline="")
        self.first = {"json": True, "dcsa": True}
        if "csv" in formats:
            self.generic = csv.DictWriter(self.handles["csv"], FIELDS, lineterminator="\n")
            self.generic.writeheader()
        if "tms" in formats:
            columns = [TMS_COLUMNS[name] for name in FIELDS]
            self.tms = csv.DictWriter(self.handles["tms"], columns, lineterminator="\n")
            self.tms.writeheader()
        for fmt in ("json", "dcsa"):
            if fmt in formats:
                self.handles[fmt].write("[")

    def _array(self, fmt: str, item: dict[str, Any]) -> None:
        text = json.dumps(item, sort_keys=True, ensure_ascii=False)
        self.handles[fmt].write(("\n" if self.first[fmt] else ",\n") + text)
        self.first[fmt] = False

    def write(self, row: dict[str, str]) -> None:
        if "csv" in self.formats:
            self.generic.writerow(row)
        if "json" in self.formats:
            self._array("json", row)
        if "tms" in self.formats:
            label = dict(row, event_code_src=TMS_LABELS[row["event_code_src"]])
            label["event_time_type"] = label["event_time_type"].capitalize()
            self.tms.writerow({TMS_COLUMNS[k]: v for k, v in label.items()})
        if "dcsa" in self.formats and row["mode"] == "sea" and row["event_code_src"] in DCSA_CODES:
            self._array("dcsa", dcsa_event(row))

    def close(self) -> None:
        for fmt in ("json", "dcsa"):
            if fmt in self.formats:
                self.handles[fmt].write("\n]\n")
        for handle in self.handles.values():
            handle.close()


def dcsa_event(row: dict[str, str]) -> dict[str, Any]:
    """The row as a DCSA Track & Trace 2.2 event (the fields this demonstration uses)."""
    kind, code_field, code = DCSA_CODES[row["event_code_src"]]
    event: dict[str, Any] = {
        "eventType": kind,
        code_field: code,
        "eventClassifierCode": "ACT" if row["event_time_type"] == "actual" else "EST",
        "eventDateTime": row["event_time"],
        "eventCreatedDateTime": row["received_at"],
    }
    references = [{"documentReferenceType": "BKG", "documentReferenceValue": row["shipment_ref"]}]
    if row["bl_no"]:
        references.append({"documentReferenceType": "TRD", "documentReferenceValue": row["bl_no"]})
    if kind == "SHIPMENT":
        event.update(documentTypeCode="BKG", documentID=row["shipment_ref"])
    else:
        event["documentReferences"] = references
    if kind == "EQUIPMENT":
        event["equipmentReference"] = row["container_no"]
        event["emptyIndicatorCode"] = "LADEN"
        event["eventLocation"] = {"UNLocationCode": row["location_code"]}
    if kind == "TRANSPORT":
        event["transportCall"] = {
            "UNLocationCode": row["location_code"],
            "modeOfTransport": "VESSEL",
        }
    return event


def write_batch(
    folder: Path,
    spec: ReplaySpec,
    formats: tuple[str, ...] = ("csv", "json", "tms", "dcsa"),
    as_of: datetime = AS_OF,
) -> dict[str, int]:
    """Write the formats, the batch metadata and the answer key. Returns row and shipment counts."""
    folder.mkdir(parents=True, exist_ok=True)
    writer = _Writer(folder, formats)
    key: list[dict[str, Any]] = []
    rows = 0
    try:
        for trip in journeys(spec, as_of):
            for row in trip.rows:
                writer.write(row)
            rows += len(trip.rows)
            if trip.rows:
                key.append(
                    {
                        "shipment_ref": trip.ref,
                        "feed": FEEDS[trip.mode],
                        "mode": trip.mode,
                        "defects": trip.defects,
                        "expected_flags": sorted(trip.expected),
                    }
                )
    finally:
        writer.close()
    meta = {"fixture_version": 2, **spec.model_dump(), "as_of": utc_text(as_of)}
    (folder / METADATA).write_text(json.dumps(meta, sort_keys=True) + "\n", encoding="utf-8")
    buffer = io.StringIO()
    json.dump(key, buffer, sort_keys=True, ensure_ascii=False, indent=1)
    (folder / ANSWER_KEY).write_text(buffer.getvalue() + "\n", encoding="utf-8")
    return {"rows": rows, "shipments": len(key)}
