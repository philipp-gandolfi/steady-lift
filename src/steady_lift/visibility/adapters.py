"""Input adapters. Each yields input rows with the generic field names and a resolved event type.

Formats:
- csv:   generic CSV with the documented columns (docs/visibility-mapping.md)
- json:  a JSON array of objects with the same field names
- jsonl: one such object per line, for large or streamed batches
- tms:   a CargoWise-style milestone export, columns and labels from config/visibility.yaml
- dcsa:  DCSA Track & Trace 2.2 events, as a JSON array or {"events": [...]}

New sources implement MilestoneSource. A licensed ANSI X12 214/315 mapping plugs in through
X12Mapping; the repository holds no X12 content.
"""

from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any, Protocol

from .config import EventModel
from .model import FIELDS

FORMATS = ("csv", "json", "jsonl", "tms", "dcsa")
REQUIRED = (
    "shipment_ref",
    "mode",
    "event_code_src",
    "event_time",
    "event_time_type",
    "received_at",
)
OUTSIDE = "outside_model"
MALFORMED = "__malformed__"
Row = dict[str, str]


class MilestoneSource(Protocol):
    """Anything that yields (one-based row number, row) pairs in the generic field names.

    A streaming consumer (a message queue or an API poller) implements the same method and
    yields rows as they arrive; the pipeline does not need the whole input at once.
    """

    def iter_events(self) -> Iterator[tuple[int, Row]]:
        """Yield rows with the keys of model.FIELDS plus event_type."""
        ...


class X12Mapping(Protocol):
    """Extension point for a licensed X12 214 or 315 mapping, for example one that follows the
    DoD Transportation EDI conventions 214.A and 315.A published by USTRANSCOM's DTEB."""

    def rows(self, transaction: Mapping[str, Any]) -> Iterable[Row]:
        """Turn one parsed transaction set into rows in the generic field names."""
        ...


def _token(text: str) -> str:
    return re.sub(r"[\s\-/]+", "_", text.strip().lower())


class _Resolver:
    """Shared value mapping for event codes, modes and time types."""

    def __init__(self, model: EventModel) -> None:
        self.model = model
        self.types = {name: name for name in model.event_types}
        self.types.update({_token(k): v for k, v in model.generic.synonyms.items()})
        self.tms = {k.strip().lower(): v for k, v in model.tms_export.milestones.items()}
        self.modes = {k.lower(): v for k, v in model.generic.modes.items()}
        self.times = {k.lower(): v for k, v in model.generic.time_types.items()}

    def generic(self, row: Row) -> Row:
        row["event_type"] = self.types.get(_token(row["event_code_src"]), "")
        return self._common(row)

    def tms_row(self, row: Row) -> Row:
        row["event_type"] = self.tms.get(row["event_code_src"].strip().lower(), "")
        return self._common(row)

    def _common(self, row: Row) -> Row:
        row["mode"] = self.modes.get(row["mode"].strip().lower(), "")
        row["event_time_type"] = self.times.get(row["event_time_type"].strip().lower(), "")
        return row


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, int | float | str):
        return str(value)
    raise TypeError("nested value")


def _record(item: Any, names: Mapping[str, str]) -> Row:
    """Map a source record to the generic field names. Malformed records are marked, not dropped."""
    if not isinstance(item, Mapping):
        return {MALFORMED: "1"}
    try:
        row = {field: _text(item.get(source)) for field, source in names.items()}
    except TypeError:
        return {MALFORMED: "1"}
    return row


def _check_columns(found: Iterable[str] | None, expected: Mapping[str, str], path: Path) -> None:
    present = set(found or [])
    missing = [expected[f] for f in REQUIRED if expected[f] not in present]
    if missing:
        raise ValueError(f"{path.name}: missing columns {', '.join(missing)}")


class CsvSource:
    """Generic CSV or the TMS export, read row by row."""

    def __init__(self, path: Path, resolver: _Resolver, names: Mapping[str, str], tms: bool):
        self.path, self.resolver, self.names, self.tms = path, resolver, names, tms

    def iter_events(self) -> Iterator[tuple[int, Row]]:
        with self.path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            _check_columns(reader.fieldnames, self.names, self.path)
            pairs = list(self.names.items())
            resolve = self.resolver.tms_row if self.tms else self.resolver.generic
            for number, raw in enumerate(reader, 1):
                if None in raw or None in raw.values():  # too many or too few fields
                    yield number, {MALFORMED: "1"}
                    continue
                # csv yields text only, so the values need no type check.
                yield number, resolve({field: raw.get(source) or "" for field, source in pairs})


class JsonSource:
    """Generic JSON array or JSON Lines."""

    def __init__(self, path: Path, resolver: _Resolver, lines: bool) -> None:
        self.path, self.resolver, self.lines = path, resolver, lines
        self.names = {field: field for field in FIELDS}

    def _items(self) -> Iterator[Any]:
        with self.path.open(encoding="utf-8-sig") as stream:
            if self.lines:
                for line in stream:
                    if line.strip():
                        try:
                            yield json.loads(line)
                        except json.JSONDecodeError:
                            yield None
                return
            data = json.load(stream)
        if not isinstance(data, list):
            raise ValueError(f"{self.path.name}: expected a JSON array of milestone records")
        yield from data

    def iter_events(self) -> Iterator[tuple[int, Row]]:
        for number, item in enumerate(self._items(), 1):
            row = _record(item, self.names)
            if MALFORMED not in row:
                if any(isinstance(item, Mapping) and field not in item for field in REQUIRED):
                    row = {MALFORMED: "1"}
                else:
                    row = self.resolver.generic(row)
            yield number, row


class DcsaSource:
    """DCSA Track & Trace 2.2 events. Shipment key: booking, then transport document, then
    equipment reference. Received time: eventCreatedDateTime, the publisher's record time."""

    CODE_FIELD = {
        "SHIPMENT": "shipmentEventTypeCode",
        "TRANSPORT": "transportEventTypeCode",
        "EQUIPMENT": "equipmentEventTypeCode",
    }

    def __init__(self, path: Path, model: EventModel) -> None:
        self.path, self.model = path, model

    def _events(self) -> list[Any]:
        with self.path.open(encoding="utf-8-sig") as stream:
            data = json.load(stream)
        if isinstance(data, Mapping):
            data = data.get("events")
        if not isinstance(data, list):
            raise ValueError(f"{self.path.name}: expected a JSON array of DCSA events")
        return data

    @staticmethod
    def _references(event: Mapping[str, Any]) -> dict[str, str]:
        found: dict[str, str] = {}
        if event.get("eventType") == "SHIPMENT" and event.get("documentID"):
            found[str(event.get("documentTypeCode"))] = str(event["documentID"])
        for item in event.get("documentReferences") or []:
            if isinstance(item, Mapping):
                kind = str(item.get("documentReferenceType", ""))
                found.setdefault(kind, str(item.get("documentReferenceValue", "")))
        return found

    @staticmethod
    def _location(event: Mapping[str, Any]) -> str:
        for holder in (event.get("eventLocation"), event.get("transportCall")):
            if isinstance(holder, Mapping):
                nested = holder.get("location")
                for place in (holder, nested if isinstance(nested, Mapping) else {}):
                    code = place.get("UNLocationCode")
                    if code:
                        return str(code)
        return ""

    def _row(self, event: Any) -> Row:
        if not isinstance(event, Mapping):
            return {MALFORMED: "1"}
        kind = str(event.get("eventType", ""))
        code = str(event.get(self.CODE_FIELD.get(kind, ""), ""))
        key = f"{kind} {code}"
        event_type = self.model.dcsa.codes.get(key)
        if event_type == "booked" and event.get("documentTypeCode") not in (None, "BKG"):
            event_type = None
        if event_type is None:
            event_type = OUTSIDE if kind in self.CODE_FIELD and code else ""
        refs = self._references(event)
        equipment = str(event.get("equipmentReference") or "")
        classifier = str(event.get("eventClassifierCode", ""))
        return {
            "shipment_ref": refs.get("BKG") or refs.get("TRD") or equipment,
            "tcn": "",
            "mode": "sea",
            "event_code_src": key,
            "event_type": event_type,
            "event_time": str(event.get("eventDateTime") or ""),
            "event_time_type": self.model.dcsa.classifiers.get(classifier, ""),
            "location_code": self._location(event),
            "received_at": str(event.get("eventCreatedDateTime") or ""),
            "container_no": equipment,
            "awb_no": "",
            "bl_no": refs.get("TRD", ""),
            "carrier": "",
            "source_system": "",
        }

    def iter_events(self) -> Iterator[tuple[int, Row]]:
        for number, event in enumerate(self._events(), 1):
            yield number, self._row(event)


def detect_format(path: Path, model: EventModel) -> str:
    """Guess the format from the extension and the first record or header."""
    suffix = path.suffix.lower()
    if suffix in (".jsonl", ".ndjson"):
        return "jsonl"
    with path.open(encoding="utf-8-sig", newline="") as stream:
        head = stream.read(65536)
    if suffix == ".json":
        return "dcsa" if '"eventType"' in head else "json"
    header = next(csv.reader(io.StringIO(head)), [])
    columns = {name.strip() for name in header}
    if model.tms_export.columns["shipment_ref"] in columns:
        return "tms"
    if "shipment_ref" in columns:
        return "csv"
    raise ValueError(f"{path.name}: unknown format; use --format csv, json, jsonl, tms or dcsa")


def open_source(path: Path, model: EventModel, fmt: str | None = None) -> tuple[str, Any]:
    """Return the format name and a MilestoneSource for one input file."""
    if not path.is_file():
        raise ValueError(f"{path}: no such file")
    if path.stat().st_size > model.limits.max_input_bytes:
        raise ValueError(f"{path.name}: larger than the configured input limit")
    fmt = fmt or detect_format(path, model)
    resolver = _Resolver(model)
    if fmt == "csv":
        return fmt, CsvSource(path, resolver, {f: f for f in FIELDS}, tms=False)
    if fmt == "tms":
        names = {field: model.tms_export.columns.get(field, "") for field in FIELDS}
        return fmt, CsvSource(path, resolver, names, tms=True)
    if fmt in ("json", "jsonl"):
        return fmt, JsonSource(path, resolver, lines=fmt == "jsonl")
    if fmt == "dcsa":
        return fmt, DcsaSource(path, model)
    raise ValueError(f"unknown format {fmt!r}; use one of {', '.join(FORMATS)}")
