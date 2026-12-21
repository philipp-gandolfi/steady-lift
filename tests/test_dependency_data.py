"""Scoring and mapping boundaries, transaction integrity, and annual-fact selection."""

import csv
from datetime import date
from decimal import Decimal
from zipfile import ZipFile

import pytest

from steady_lift.core.provenance import Source
from steady_lift.dependency.api import AWARD_FIELDS, Archive, date_slices
from steady_lift.dependency.awards import Action, Vendor, classify, read_actions, rollup
from steady_lift.dependency.matching import Match, Matcher, cik_of, load_overrides, normalize
from steady_lift.dependency.revenue import Revenue, RevenueFact, select_revenue
from steady_lift.dependency.scoring import score_vendor

CAPTURE = Source(
    dataset="Synthetic test evidence",
    url="https://example.com/evidence",
    retrieved_at="2026-12-04T12:00:00Z",
)
START = date(2024, 10, 1)
END = date(2025, 9, 30)


def action(key, amount, uei="EXAMPL000001", parent="", label="FIRM FIXED PRICE"):
    return Action(
        key,
        START,
        "97AS",
        uei,
        "Example Tested Corp",
        parent,
        "Example Tested Holdings",
        Decimal(amount),
        "",
        label,
        CAPTURE,
        False,
        "Corporate Entity",
        "false",
    )


@pytest.mark.parametrize(
    ("code", "label", "expected"),
    [
        ("J", "", "fixed_price"),
        ("U", "", "cost_reimbursement"),
        ("Z", "", "other"),
        ("?", "", "unknown"),
        ("", "COST NO FEE", "cost_reimbursement"),
        ("", "LABOR HOURS", "other"),
        ("", "fixed-price award fee", "fixed_price"),
    ],
)
def test_contract_pricing(code, label, expected, settings):
    assert classify(code, label, settings.contract_pricing) == expected


def test_count_mismatch_and_scope(tmp_path):
    path = tmp_path / "raw.csv"
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, AWARD_FIELDS)
        writer.writeheader()
        writer.writerow(
            {
                **dict.fromkeys(AWARD_FIELDS, ""),
                "contract_transaction_unique_key": "example",
                "action_date": START,
                "funding_sub_agency_code": "97AS",
                "recipient_name": "Example Corp",
                "federal_action_obligation": "123.45",
            }
        )
    zipped = tmp_path / "example.zip"
    with ZipFile(zipped, "w") as file:
        file.write(path, "transaction.csv")
    assert list(read_actions(Archive(zipped, CAPTURE, START, END, 1), "97AS"))[0].amount == Decimal(
        "123.45"
    )
    with pytest.raises(ValueError, match="row-count mismatch"):
        list(read_actions(Archive(zipped, CAPTURE, START, END, 2), "97AS"))
    with pytest.raises(ValueError, match="outside"):
        list(read_actions(Archive(zipped, CAPTURE, START, END, 1), "0000"))
    with pytest.raises(ValueError, match="missing required columns"):
        path.write_text("wrong_column\nfoo\n") and list(
            read_actions(Archive(path, CAPTURE, START, END), "97AS")
        )


def test_rollup_scope_conflict_and_duplicate_keys(settings, tmp_path):
    inputs = [
        action("x", "50", parent="EXAMPL000007"),
        action("y", "-10", parent="EXAMPL000008"),
        action("z", "20", uei=""),
    ]
    result = rollup(inputs, settings.contract_pricing, 2, tmp_path / "keys.sqlite")
    assert [v.net for v in result.ranked] == [50, 20]
    assert result.ranked[0].source_conflict
    assert result.ranked[1].ambiguous_scope
    assert result.totals["included_net_usd"] == 60
    with pytest.raises(ValueError, match="Repeated"):
        rollup([inputs[0], inputs[0]], settings.contract_pricing, 2, tmp_path / "dup.sqlite")


def test_month_windows_are_disjoint():
    monthly = date_slices(START, END, 1)
    assert len(monthly) == 12
    assert monthly[0] == (START, date(2024, 10, 31))
    assert monthly[-1] == (date(2025, 9, 1), END)
    assert date_slices(START, END, 12) == [(START, END)]


def test_name_validation_and_manual_override(tmp_path, cutoffs):
    assert normalize("Société Steel & Sons, L.L.C.") == "societe steel and sons"
    assert cik_of("123") == "0000000123"
    for invalid in ("0", "A", 12345678901):
        with pytest.raises(ValueError, match="CIK"):
            cik_of(invalid)
    matcher = Matcher(
        {"0": {"title": "Example Group Inc.", "cik_str": 7}}, CAPTURE, cutoffs.matching
    )
    unknown = Vendor("NAME:example group", recipient_names={"Example Group LLC": 1})
    assert matcher.match(unknown, {}).method == "unverified_group"
    vendor = Vendor("EXAMPL000001", recipient_names={"Unrelated Name LLC": 1})
    assert matcher.match(vendor, {}).method == "no_candidate"

    overrides = tmp_path / "dependency_overrides.csv"
    overrides.write_text(
        "uei,cik,disposition,source_url,note\n"
        "EXAMPL000001,7,issuer,https://example.com,Test evidence\n"
    )
    mapping = load_overrides(overrides, CAPTURE.retrieved_at)
    assert matcher.match(vendor, mapping).cik == "0000000007"
    overrides.write_text(
        overrides.read_text() + "EXAMPL000001,7,issuer,https://example.com,Duplicate\n"
    )
    with pytest.raises(ValueError, match="duplicate"):
        load_overrides(overrides, CAPTURE.retrieved_at)


def test_revenue_period_currency_amendments_and_tag_priority(settings, cutoffs):
    first = {
        "start": str(START),
        "end": str(END),
        "filed": "2025-11-22",
        "form": "10-K",
        "accn": "9900000001-25-000001",
        "val": 100,
    }
    latest = {
        **first,
        "filed": "2026-01-20",
        "form": "10-K/A",
        "accn": "9900000001-26-000001",
        "val": 110,
    }
    raw = {
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "units": {
                        "USD": [first, latest, {**latest, "val": "NaN"}, {"start": "bad"}],
                        "EUR": [{**latest, "val": 99}],
                    }
                }
            }
        }
    }
    selected = select_revenue(
        raw, CAPTURE, START, END, settings.sec["tags"], settings.sec["forms"], cutoffs.period
    )
    assert selected.chosen is not None
    assert selected.chosen.value == 110
    assert {fact.outcome for fact in selected.facts} == {"selected", "alternative_usd", "non_usd"}
    latest["val"] = 0
    chosen = select_revenue(
        raw, CAPTURE, START, END, settings.sec["tags"], settings.sec["forms"], cutoffs.period
    )
    assert chosen.chosen is None
    assert "nonpositive" in chosen.reason


def test_score_scope_holdbacks(settings, cutoffs):
    vendor = Vendor("EXAMPL000001", source_conflict=True)
    row = action("z", "40")
    vendor.add(row, classify(row.pricing_code, row.pricing_label, settings.contract_pricing))
    match = Match(
        method="exact_name", cik="0000000010", score=1, explanation="Test", sources=[CAPTURE]
    )
    fact = RevenueFact(
        taxonomy="us-gaap",
        tag="Revenues",
        unit="USD",
        value=50,
        start=START,
        end=END,
        filed=date(2025, 11, 30),
        form="10-K",
        accession="9900000001-25-000001",
        overlap_days=365,
    )
    revenue = Revenue(fact, [fact], CAPTURE, "test", CAPTURE)
    result = score_vendor(
        vendor, 1, match, revenue, cutoffs, CAPTURE.retrieved_at, START, END, CAPTURE, True
    )
    assert set(result.flags) == {"conflicting_parent_uei", "shared_candidate_cik"}
    assert next(item for item in result.indicators if item.key == "dependency_ratio").value is None
    assert not cutoffs.bands.dependency_review.contains(Decimal("0.09999999999999999999"))


def test_override_review_dates(tmp_path):
    header = "uei,cik,disposition,source_url,note,reviewed_on\n"
    row = "EXAMPL000001,7,issuer,https://example.com/evidence,Checked filing scope,"
    path = tmp_path / "overrides.csv"

    path.write_text(header + row + "2026-11-30\n")
    (override,) = load_overrides(path, CAPTURE.retrieved_at, require_review_date=True).values()
    assert override.source.retrieved_at == "2026-11-30T00:00:00Z"

    path.write_text(header + row + "\n")
    with pytest.raises(ValueError, match="reviewed_on"):
        load_overrides(path, CAPTURE.retrieved_at, require_review_date=True)
    (fallback,) = load_overrides(path, CAPTURE.retrieved_at).values()
    assert fallback.source.retrieved_at == CAPTURE.retrieved_at

    path.write_text(header + row + "30.11.2026\n")
    with pytest.raises(ValueError, match="invalid reviewed_on"):
        load_overrides(path, CAPTURE.retrieved_at)
