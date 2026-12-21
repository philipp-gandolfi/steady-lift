"""Map SEC companyfacts to comparable annual and trailing financial statements."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from math import isfinite
from typing import Any

from steady_lift.core.provenance import Source

from .models import Observed

ANNUAL_FORMS = {"10-K", "20-F", "40-F"}
INTERIM_FORMS = {"10-Q", "6-K"}
NAMES: dict[str, tuple[str, ...]] = {
    "assets": ("Assets",),
    "current_assets": ("AssetsCurrent", "CurrentAssets"),
    "current_liabilities": ("LiabilitiesCurrent", "CurrentLiabilities"),
    "liabilities": ("Liabilities",),
    "cash": ("CashAndCashEquivalentsAtCarryingValue", "CashAndCashEquivalents"),
    "retained": ("RetainedEarningsAccumulatedDeficit", "RetainedEarnings"),
    "equity": (
        "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
        "Equity",
        "StockholdersEquity",
    ),
    "total_equity": (
        "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
        "Equity",
    ),
    "parent_equity": ("StockholdersEquity", "EquityAttributableToOwnersOfParent"),
    "noncontrolling_interest": ("MinorityInterest", "NoncontrollingInterests"),
    "debt": (
        "DebtAndFinanceLeaseObligations",
        "LongTermDebtAndCapitalLeaseObligations",
        "Borrowings",
    ),
    "debt_noncurrent": (
        "LongTermDebtAndFinanceLeaseObligationsNoncurrent",
        "LongTermDebtNoncurrent",
        "NoncurrentBorrowings",
    ),
    "debt_current": (
        "LongTermDebtAndFinanceLeaseObligationsCurrent",
        "LongTermDebtCurrent",
        "CurrentPortionOfLongtermBorrowings",
    ),
    "short_debt": ("ShortTermBorrowings", "ShortTermDebtCurrent"),
    "all_current_debt": ("CurrentBorrowings", "DebtCurrent"),
    "revenue": (
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "Revenues",
        "SalesRevenueNet",
        "Revenue",
    ),
    "operating_income": (
        "OperatingIncomeLoss",
        "ProfitLossFromOperatingActivities",
        "OperatingProfitLoss",
    ),
    "operating_expenses": ("OperatingExpenses", "OperatingExpense"),
    "da": (
        "DepreciationDepletionAndAmortization",
        "DepreciationDepletionAndAmortizationPropertyPlantAndEquipment",
        "DepreciationAndAmortisationExpense",
    ),
    "depreciation": (
        "Depreciation",
        "DepreciationExpense",
        "DepreciationPropertyPlantAndEquipment",
    ),
    "amortization": (
        "AmortizationOfIntangibleAssets",
        "AmortizationOfIntangibleAssetsExpense",
        "AmortisationExpense",
    ),
    "interest": (
        "InterestExpense",
        "InterestAndDebtExpense",
        "InterestExpenseBorrowings",
        "InterestExpenseNonoperating",
    ),
    "fuel_common": ("FuelExpense", "FuelCosts", "FuelAndOilExpense"),
    "fuel_air": (
        "AircraftFuelExpense",
        "AircraftFuel",
        "AircraftFuelAndRelatedTaxes",
        "FuelAndRelatedTaxes",
    ),
    "fuel_sea": ("BunkerFuelExpense", "VesselFuelExpense", "BunkerCosts", "BunkerFuelCosts"),
}
BALANCES = frozenset(
    (
        "assets",
        "current_assets",
        "current_liabilities",
        "liabilities",
        "cash",
        "retained",
        "equity",
        "total_equity",
        "parent_equity",
        "noncontrolling_interest",
        "debt",
        "debt_noncurrent",
        "debt_current",
        "short_debt",
        "all_current_debt",
    )
)


@dataclass(frozen=True)
class Fact:
    """One consolidated fiscal context in a standard taxonomy."""

    concept: str
    currency: str
    start: date | None
    end: date
    filed: date
    form: str
    fp: str
    accession: str
    value: float


@dataclass(frozen=True)
class Statement:
    """Aligned fiscal facts, kept in one reporting currency."""

    start: date
    end: date
    label: str
    currency: str
    values: dict[str, Observed]


def _calendar_date(value: str) -> date:
    return date.fromisoformat(value)


class CompanyFacts:
    """Resolve SEC facts by taxonomy, fiscal context, and filing date."""

    def __init__(
        self,
        payload: dict[str, Any],
        source: Source,
        as_of: date,
        filer: str,
        mode: str,
        parameters: dict[str, Any],
    ) -> None:
        self.source = source
        self.as_of = as_of
        self.parameters = parameters
        self.facts: dict[str, list[Fact]] = defaultdict(list)
        taxonomies = ("ifrs-full", "us-gaap") if filer == "sec_20f" else ("us-gaap", "ifrs-full")
        candidates = dict(NAMES)
        branch = NAMES.get(f"fuel_{mode}", ())
        candidates["fuel"] = branch + NAMES["fuel_common"]
        for field, names in candidates.items():
            for taxonomy in taxonomies:
                concepts = payload.get("facts", {}).get(taxonomy, {})
                for name in names:
                    for unit, entries in concepts.get(name, {}).get("units", {}).items():
                        if len(unit) == 3 and unit.isalpha() and unit.isupper():
                            for entry in entries:
                                fact = self._parse(f"{taxonomy}:{name}", unit, entry)
                                if fact is not None:
                                    self.facts[field].append(fact)

    def _parse(self, concept: str, currency: str, entry: dict[str, Any]) -> Fact | None:
        try:
            start = _calendar_date(entry["start"]) if entry.get("start") else None
            end, filed = _calendar_date(entry["end"]), _calendar_date(entry["filed"])
            value = float(entry["val"])
            form = entry["form"].removesuffix("/A")
            if (
                not isfinite(value)
                or filed > self.as_of
                or filed < end
                or (start is not None and start > end)
                or form not in ANNUAL_FORMS | INTERIM_FORMS
            ):
                return None
            return Fact(
                concept,
                currency,
                start,
                end,
                filed,
                form,
                entry.get("fp", ""),
                entry.get("accn", ""),
                value,
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            return None

    def _setting(self, key: str) -> int:
        return self.parameters[key]["value"]

    def _annual_fact(self, fact: Fact) -> bool:
        return (
            fact.start is not None
            and fact.form in ANNUAL_FORMS
            and self._setting("annual_window_min_days")
            <= (fact.end - fact.start).days + 1
            <= self._setting("annual_window_max_days")
        )

    def _select(self, field: str, currency: str, start: date | None, end: date) -> Fact | None:
        eligible = [
            fact
            for fact in self.facts[field]
            if (fact.start, fact.end, fact.currency) == (start, end, currency)
        ]
        # Once a context is selected, prefer the newest filing over a legacy tag.
        return max(eligible, key=lambda fact: fact.filed, default=None)

    def _observe(self, fact: Fact) -> Observed:
        start = f"{fact.start} to " if fact.start else ""
        note = (
            f"{fact.concept}, {fact.currency}, {start}{fact.end}, "
            f"filed {fact.filed} / {fact.accession}."
        )
        source = self.source.model_copy(update={"note": note})
        return Observed(fact.value, (source,))

    def _base(self, anchor: Fact, label: str) -> Statement:
        assert anchor.start is not None
        values = {}
        for key in self.facts:
            start = None if key in BALANCES else anchor.start
            fact = self._select(key, anchor.currency, start, anchor.end)
            if fact:
                values[key] = self._observe(fact)
        return Statement(anchor.start, anchor.end, label, anchor.currency, values)

    def annual(self) -> list[Statement]:
        """Build annual statements, returned newest first with distinct period ends."""
        anchors: dict[date, Fact] = {}
        for field in ("revenue", "operating_income", "operating_expenses"):
            for fact in sorted(self.facts[field], key=lambda item: item.filed, reverse=True):
                if self._annual_fact(fact):
                    anchors.setdefault(fact.end, fact)
        return [
            self._base(anchors[end], f"FY ending {end}")
            for end in sorted(anchors, reverse=True)[: 1 + self._setting("financial_years")]
        ]

    def ttm(self, annual: list[Statement]) -> Statement | None:
        """Roll forward the latest annual statement using two aligned year-to-date contexts."""
        if not annual:
            return None
        year = annual[0]
        start = year.end + timedelta(days=1)
        candidates = [fact for fact in self.facts["revenue"] if fact.form in INTERIM_FORMS]
        current = [
            fact
            for fact in candidates
            if fact.start == start and fact.end > year.end and fact.fp in {"Q1", "Q2", "Q3"}
        ]
        current.sort(key=lambda fact: (fact.end, fact.filed), reverse=True)
        tolerance = self._setting("fiscal_alignment_days")
        for recent in current:
            prior = [
                fact
                for fact in candidates
                if fact.start == year.start
                and fact.end < year.end
                and fact.fp == recent.fp
                and fact.currency == year.currency == recent.currency
                and abs((fact.end - year.start).days - (recent.end - start).days) <= tolerance
            ]
            previous = max(prior, key=lambda fact: (fact.filed, fact.end), default=None)
            if previous is not None:
                return self._rolling(year, recent, previous)
        return None

    def _rolling(self, annual: Statement, recent: Fact, prior: Fact) -> Statement:
        values = {}
        for key in self.facts:
            if key in BALANCES:
                fact = self._select(key, annual.currency, None, recent.end)
                if fact:
                    values[key] = self._observe(fact)
                continue
            baseline = annual.values.get(key)
            current = self._select(key, annual.currency, recent.start, recent.end)
            prior_value = self._select(key, annual.currency, prior.start, prior.end)
            if baseline and current and prior_value:
                current_obs = self._observe(current)
                past_obs = self._observe(prior_value)
                values[key] = Observed(
                    baseline.value + current_obs.value - past_obs.value,
                    baseline.sources + current_obs.sources + past_obs.sources,
                )
        assert prior.end is not None
        return Statement(
            prior.end + timedelta(days=1),
            recent.end,
            f"TTM to {recent.end}",
            annual.currency,
            values,
        )
