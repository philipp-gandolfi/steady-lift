"""Turn an input row into a normalized event, a rejection, or a record outside the event model."""

from __future__ import annotations

import sys
from datetime import datetime

from .adapters import MALFORMED, OUTSIDE, Row
from .checks import (
    air_waybill_id,
    bill_of_lading_id,
    container_id,
    location_id,
    tcn_id,
    utc_time,
)
from .config import EventModel
from .model import ISSUE_BIT, Event, Rejection

intern = sys.intern


class Outside:
    """A valid record whose event code lies outside the event model (counted, not scored)."""

    __slots__ = ()


OUTSIDE_MODEL = Outside()


class Normalizer:
    """Validate rows against the event model and the UN/LOCODE reference list."""

    def __init__(self, model: EventModel, locations: frozenset[str], default_feed: str) -> None:
        self.model = model
        self.locations = locations
        self.default_feed = default_feed
        self.limit = model.limits.max_field_length
        self.location_optional = frozenset(model.location_optional)

    def _time(self, text: str) -> datetime | None:
        try:
            return utc_time(text)
        except ValueError:
            return None

    def __call__(self, number: int, row: Row) -> Event | Rejection | Outside:
        feed = intern((row.get("source_system") or "").strip() or self.default_feed)
        shipment = intern((row.get("shipment_ref") or "").strip())
        received = self._time(row.get("received_at", ""))

        def reject(reason: str) -> Rejection:
            return Rejection(number, feed, shipment, received, reason)

        if MALFORMED in row:
            return reject("malformed_record")
        if max(map(len, row.values())) > self.limit:
            return reject("field_too_long")
        if row["event_type"] == OUTSIDE:
            return OUTSIDE_MODEL
        if not shipment:
            return reject("missing_shipment_ref")
        mode = row["mode"]
        if not mode:
            return reject("invalid_mode")
        if not row["event_type"]:
            return reject("unknown_event_code")
        time_type = row["event_time_type"]
        if not time_type:
            return reject("invalid_time_type")
        happened = self._time(row["event_time"])
        if happened is None:
            return reject("invalid_event_time")
        if received is None:
            return reject("invalid_received_at")

        issues = 0
        raw_location = row.get("location_code", "").strip()
        location = location_id(raw_location) if raw_location else None
        if not raw_location:
            if row["event_type"] not in self.location_optional:
                issues |= ISSUE_BIT["missing_location"]
        elif location is None:
            issues |= ISSUE_BIT["invalid_location"]
        elif location not in self.locations:
            issues |= ISSUE_BIT["unknown_location"]

        checked: dict[str, str | None] = {}
        refs = 0
        for bit, (field, check, short) in enumerate(
            (
                ("container_no", container_id, "container"),
                ("bl_no", bill_of_lading_id, "bl"),
                ("awb_no", air_waybill_id, "awb"),
            )
        ):
            supplied = row.get(field, "").strip()
            value = check(supplied) if supplied else None
            if supplied:
                refs |= 1 << bit
                if value is None:
                    issues |= ISSUE_BIT[f"invalid_{short}"]
            checked[field] = intern(value) if value else None
        supplied_tcn = row.get("tcn", "").strip()
        tcn = tcn_id(supplied_tcn) if supplied_tcn else None
        if supplied_tcn and tcn is None:
            issues |= ISSUE_BIT["invalid_tcn"]
        if time_type == "actual" and received < happened:
            issues |= ISSUE_BIT["negative_latency"]
        return Event(
            row=number,
            feed=feed,
            shipment_ref=shipment,
            tcn=intern(tcn) if tcn else None,
            mode=mode,
            event_type=row["event_type"],
            event_code_src=intern(row["event_code_src"].strip()),
            event_time=happened,
            time_type=time_type,
            received_at=received,
            location_code=intern(location) if location else None,
            container_no=checked["container_no"],
            awb_no=checked["awb_no"],
            bl_no=checked["bl_no"],
            carrier=intern(row.get("carrier", "").strip()),
            issues=issues,
            refs=refs,
        )
