"""Event model of the Visibility Bridge: one normalized milestone per accepted input row."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

MODES = ("sea", "air")
TIME_TYPES = ("actual", "estimated", "planned")
FIELDS = (
    "shipment_ref",
    "tcn",
    "mode",
    "event_code_src",
    "event_time",
    "event_time_type",
    "location_code",
    "received_at",
    "container_no",
    "awb_no",
    "bl_no",
    "carrier",
    "source_system",
)

# Row-level issues. An accepted row with any of them is not counted as valid. Missing references
# are judged per shipment (quality.py), because some formats carry a reference on some rows only.
ISSUES = (
    "missing_location",
    "invalid_location",
    "unknown_location",
    "invalid_container",
    "invalid_bl",
    "invalid_awb",
    "invalid_tcn",
    "negative_latency",
)
ISSUE_BIT = {name: 1 << index for index, name in enumerate(ISSUES)}
LOCATION_ISSUES = ISSUE_BIT["missing_location"] | ISSUE_BIT["invalid_location"]
LOCATION_ISSUES |= ISSUE_BIT["unknown_location"]
INVALID_IDENTIFIER = ISSUE_BIT["invalid_container"] | ISSUE_BIT["invalid_bl"]
INVALID_IDENTIFIER |= ISSUE_BIT["invalid_awb"] | ISSUE_BIT["invalid_tcn"]
REFERENCE_LABELS = {"container_no": "container", "bl_no": "bill of lading", "awb_no": "air waybill"}

# Reasons for rows that cannot become events. They count against validity.
REJECTIONS = (
    "missing_shipment_ref",
    "invalid_mode",
    "unknown_event_code",
    "invalid_time_type",
    "invalid_event_time",
    "invalid_received_at",
    "field_too_long",
    "malformed_record",
)

# Shipment flags, most urgent first. The order sets the order of the exception list.
FLAGS = (
    "gone_dark",
    "overdue_milestone",
    "reported_exception",
    "missing_milestone",
    "sequence_error",
    "negative_latency",
    "conflicting_tcn",
    "invalid_identifier",
    "missing_reference",
    "location_issue",
    "late_receipt",
    "rejected_rows",
)
FLAG_LABELS = {
    "gone_dark": "No update after threshold",
    "overdue_milestone": "Overdue milestone",
    "reported_exception": "Carrier exception",
    "missing_milestone": "Missing milestone",
    "sequence_error": "Out of sequence",
    "negative_latency": "Actual event time follows report time",
    "conflicting_tcn": "Conflicting Transportation Control Numbers",
    "invalid_identifier": "Invalid identifier",
    "missing_reference": "Missing reference",
    "location_issue": "Location code needs review",
    "late_receipt": "Report exceeds delay threshold",
    "rejected_rows": "Unreadable rows",
}
STATE_LABELS = {
    "gone_dark": "No update after threshold",
    "delivered": "Delivery reported",
    "in_progress": "In progress",
}
REVIEW_ACTIONS = {
    "gone_dark": "Ask the feed owner for the latest actual milestone and an updated estimate.",
    "overdue_milestone": "The estimate has passed without an actual report; confirm the status.",
    "reported_exception": "Read the carrier's exception and agree on the next step.",
    "missing_milestone": "A later milestone arrived; ask for the missing actual report.",
    "sequence_error": "Check the source clock and time zone of the milestones out of order.",
    "negative_latency": "The report predates the event; check the clocks and time zones.",
    "conflicting_tcn": (
        "Rows carry different Transportation Control Numbers; confirm the controlling one."
    ),
    "invalid_identifier": (
        "Correct the container, air waybill or Transportation Control Number that fails its check."
    ),
    "missing_reference": "Add the container, bill of lading or air waybill to the feed.",
    "location_issue": "Check the code against the current UNECE UN/LOCODE release.",
    "late_receipt": "Check source timestamps and the reporting interval.",
    "rejected_rows": "Fix the unreadable rows listed in quality.json.",
}
ISSUE_LABELS = {
    "missing_location": "no location",
    "invalid_location": "invalid UN/LOCODE format",
    "unknown_location": "code absent from the bundled reference extract",
    "invalid_container": "container check digit fails",
    "invalid_bl": "bill of lading malformed",
    "invalid_awb": "air waybill check digit fails",
    "invalid_tcn": "Transportation Control Number fails format check",
    "negative_latency": "actual event time follows report time",
    "missing_tcn": "Transportation Control Number missing on this row",
}


def issue_names(mask: int) -> list[str]:
    """Issue names set in a bit mask, in model order."""
    return [name for name in ISSUES if mask & ISSUE_BIT[name]]


@dataclass(slots=True)
class Event:
    """A normalized milestone. Times are UTC."""

    row: int
    feed: str
    shipment_ref: str
    tcn: str | None
    mode: str
    event_type: str
    event_code_src: str
    event_time: datetime
    time_type: str
    received_at: datetime
    location_code: str | None
    container_no: str | None
    awb_no: str | None
    bl_no: str | None
    carrier: str
    issues: int
    refs: int = 0  # references supplied on this row, valid or not (quality.REF_BIT)


@dataclass(slots=True, frozen=True)
class Rejection:
    """An input row that could not become an event, with its position and reason."""

    row: int
    feed: str
    shipment_ref: str
    received_at: datetime | None
    reason: str
