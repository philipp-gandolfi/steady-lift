"""Transaction parsing, contract pricing, and parent-UEI rollup."""

import csv
import io
import re
import sqlite3
from collections import Counter
from collections.abc import Iterable, Iterator
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal
from zipfile import ZipFile, is_zipfile

from steady_lift.core.provenance import Source
from steady_lift.dependency.api import AWARD_FIELDS, Archive

ZERO = Decimal(0)
Pricing = Literal["fixed_price", "cost_reimbursement", "other", "unknown"]
BUCKETS: tuple[Pricing, ...] = ("fixed_price", "cost_reimbursement", "other", "unknown")
UEI_PATTERN = re.compile(r"[A-Z0-9]{12}")


@dataclass(frozen=True)
class Action:
    """Source fields kept for one public prime contract action."""

    key: str
    day: date
    code: str
    recipient_uei: str
    recipient_name: str
    parent_uei: str
    parent_name: str
    amount: Decimal
    pricing_code: str
    pricing_label: str
    source: Source
    excluded: bool
    organizational_type: str
    sole_proprietorship: str

    @property
    def group_key(self) -> str:
        """Use reported ultimate parent, recipient, or exact-name fallback."""
        return self.parent_uei or self.recipient_uei or "NAME:" + self.recipient_name.casefold()


@dataclass
class Vendor:
    """Aggregate of the financial actions for a reported parent or recipient."""

    key: str
    net: Decimal = ZERO
    deobligations: Decimal = ZERO
    amounts: dict[Pricing, Decimal] = field(default_factory=lambda: dict.fromkeys(BUCKETS, ZERO))
    sources: dict[str, Source] = field(default_factory=dict)
    parent_names: Counter[str] = field(default_factory=Counter)
    recipient_names: Counter[str] = field(default_factory=Counter)
    child_ueis: set[str] = field(default_factory=set)
    actions: int = 0
    parent_reported: bool = False
    source_conflict: bool = False

    @property
    def uei(self) -> str | None:
        """Return the exact UEI where the provider supplied one."""
        return None if self.key.startswith("NAME:") else self.key

    @property
    def name(self) -> str:
        """Choose a parent name first, using frequency and a lexical tie-break."""
        names = self.parent_names or self.recipient_names
        if names:
            return min(names, key=lambda name: (-names[name], name.casefold(), name))
        return f"Reported parent {self.key}"

    @property
    def ambiguous_scope(self) -> bool:
        """Check whether reported cost and issuer scopes may diverge."""
        labels = self.parent_names or self.recipient_names
        return (
            self.uei is None
            or not labels
            or self.source_conflict
            or len({re.sub(r"\W", "", name.casefold()) for name in labels}) > 1
        )

    def add(self, action: Action, bucket: Pricing) -> None:
        """Accumulate one signed action and its positive pricing weight."""
        self.actions += 1
        self.net += action.amount
        self.sources[action.source.url] = action.source
        if action.amount < ZERO:
            self.deobligations += action.amount
        elif action.amount > ZERO:
            self.amounts[bucket] += action.amount
        if action.parent_uei:
            self.parent_reported = True
            if action.parent_name:
                self.parent_names[action.parent_name] += 1
        if action.recipient_uei and action.recipient_uei != self.key:
            self.child_ueis.add(action.recipient_uei)
        elif action.recipient_name:
            self.recipient_names[action.recipient_name] += 1


def clean_uei(raw: str) -> str:
    """Use a well-formed public UEI, or an empty key if it is unavailable."""
    value = raw.strip().upper()
    return value if UEI_PATTERN.fullmatch(value) else ""


def classify(code: str, description: str, configured: dict[str, list[str]]) -> Pricing:
    """Classify explicit pricing labels and fall back to documented codes."""
    label = " ".join(re.findall(r"[A-Z]+", description.upper()))
    if label.startswith(("FIRM FIXED PRICE", "FIXED PRICE")):
        return "fixed_price"
    if (
        label.startswith(("COST PLUS", "COST REIMBURSEMENT", "COST SHAR", "COST NO FEE"))
        or label == "COST CONTRACT"
    ):
        return "cost_reimbursement"
    if label.startswith(("TIME AND MATERIAL", "LABOR HOUR", "COMBINATION", "OTHER")):
        return "other"
    if code in configured["fixed_price"]:
        return "fixed_price"
    if code in configured["cost_reimbursement"]:
        return "cost_reimbursement"
    if code in configured["other"]:
        return "other"
    return "unknown"


def _action(raw: dict[str, str], archive: Archive, agency_code: str) -> Action:
    row = {field: (raw[field] or "").strip() for field in AWARD_FIELDS}
    day = date.fromisoformat(row["action_date"])
    if row["funding_sub_agency_code"] != agency_code or not archive.start <= day <= archive.end:
        raise ValueError(
            f"USAspending returned an action outside the requested window or subtier: {day}"
        )
    unique = row["contract_transaction_unique_key"]
    amount = Decimal(row["federal_action_obligation"])
    if not unique or not amount.is_finite() or amount != amount.quantize(Decimal("0.01")):
        raise ValueError("USAspending returned an invalid transaction key or obligation amount")
    org_type = row["organizational_type"]
    sole_prop = row["sole_proprietorship"]
    name = row["recipient_name"]
    excluded = (
        not name
        or "INDIVIDUAL" in org_type.upper()
        or "SOLE PROPRIET" in org_type.upper()
        or sole_prop.upper() in {"Y", "YES", "TRUE", "T", "1"}
    )
    return Action(
        unique,
        day,
        agency_code,
        clean_uei(row["recipient_uei"]),
        name,
        clean_uei(row["recipient_parent_uei"]),
        row["recipient_parent_name"],
        amount,
        row["type_of_contract_pricing_code"],
        row["type_of_contract_pricing"],
        archive.source,
        excluded,
        org_type,
        sole_prop,
    )


def _csv_actions(handle: io.TextIOBase, archive: Archive, agency_code: str) -> Iterator[Action]:
    reader = csv.DictReader(handle)
    if not set(AWARD_FIELDS).issubset(reader.fieldnames or []):
        raise ValueError("USAspending transaction CSV is missing required columns")
    for raw in reader:
        yield _action(raw, archive, agency_code)


def read_actions(archive: Archive, agency_code: str) -> Iterator[Action]:
    """Stream transaction CSV members, verifying the scope and provider row count."""
    count = 0
    if not is_zipfile(archive.path):
        if archive.path.suffix != ".csv":
            raise ValueError("USAspending download is not a ZIP file")
        with archive.path.open(encoding="utf-8-sig", newline="") as handle:
            for action in _csv_actions(handle, archive, agency_code):
                count += 1
                yield action
    else:
        with ZipFile(archive.path) as zipped:
            members = sorted(name for name in zipped.namelist() if name.lower().endswith(".csv"))
            if not members and archive.expected_rows != 0:
                raise ValueError("USAspending ZIP has no transaction CSV")
            for member in members:
                with (
                    zipped.open(member) as stream,
                    io.TextIOWrapper(stream, encoding="utf-8-sig", newline="") as text,
                ):
                    for action in _csv_actions(text, archive, agency_code):
                        count += 1
                        yield action
    if archive.expected_rows is not None and count != archive.expected_rows:
        raise ValueError(
            f"USAspending row-count mismatch: expected {archive.expected_rows}, read {count}"
        )


@dataclass
class Rollup:
    """Ranked vendor groups and input reconciliation counts."""

    groups: list[Vendor]
    ranked: list[Vendor]
    vendor_count: int
    input_count: int
    excluded_count: int
    totals: dict[str, Decimal]


def rollup(
    actions: Iterable[Action], pricing: dict[str, list[str]], top: int, keys_path: Path
) -> Rollup:
    """Rank after grouping signed obligations and detecting duplicate transaction keys."""
    vendors: dict[str, Vendor] = {}
    parents: dict[str, set[str]] = {}
    count, excluded = 0, 0
    included_net, excluded_net = ZERO, ZERO
    with closing(sqlite3.connect(keys_path)) as keys:
        keys.execute("CREATE TABLE seen (action_key TEXT PRIMARY KEY) WITHOUT ROWID")
        for action in actions:
            count += 1
            try:
                keys.execute("INSERT INTO seen VALUES (?)", (action.key,))
            except sqlite3.IntegrityError as error:
                raise ValueError(
                    "Repeated USAspending transaction key across input records"
                ) from error
            if action.excluded:
                excluded += 1
                excluded_net += action.amount
                continue
            included_net += action.amount
            if action.recipient_uei:
                parents.setdefault(action.recipient_uei, set()).add(action.group_key)
            vendor = vendors.get(action.group_key)
            if vendor is None:
                vendor = vendors[action.group_key] = Vendor(action.group_key)
            vendor.add(action, classify(action.pricing_code, action.pricing_label, pricing))
        keys.commit()
    for groups in parents.values():
        if len(groups) > 1:
            for key in groups:
                vendors[key].source_conflict = True
    groups = sorted(vendors.values(), key=lambda vendor: (-vendor.net, vendor.key))
    return Rollup(
        groups,
        groups[:top],
        len(vendors),
        count,
        excluded,
        {"included_net_usd": included_net, "excluded_net_usd": excluded_net},
    )
