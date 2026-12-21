"""Compute vendor indicators and prepare evidence-led review decisions."""

from datetime import date
from decimal import Decimal

from steady_lift.core.provenance import Source
from steady_lift.core.schema import EntityRef, Finding, Indicator, Unit
from steady_lift.dependency.awards import ZERO, Vendor
from steady_lift.dependency.config import Thresholds
from steady_lift.dependency.matching import Match
from steady_lift.dependency.revenue import Revenue, RevenueFact


class VendorFinding(Finding):
    """Finding with rank, data quality and dependency-specific audit fields."""

    group_key: str
    rank: int
    match: Match
    action_count: int
    child_ueis: list[str]
    positive_pricing_usd: dict[str, Decimal]
    net_usd: Decimal
    gross_positive_usd: Decimal
    deobligations_usd: Decimal
    revenue: RevenueFact | None
    review_reasons: list[str]


def score_vendor(
    vendor: Vendor,
    rank: int,
    match: Match,
    revenue: Revenue,
    thresholds: Thresholds,
    generated_at: str,
    start: date,
    end: date,
    agency_source: Source,
    shared_cik: bool = False,
) -> VendorFinding:
    """Calculate exact obligation totals, proxy ratio, pricing mix and review flags."""
    group_sources = [agency_source, *sorted(vendor.sources.values(), key=lambda source: source.url)]
    revenue_sources = [*match.sources, revenue.source]
    if revenue.filing is not None:
        revenue_sources.append(revenue.filing)
    fiscal_year = f"FY{end.year} ({start} to {end})"
    period = revenue.chosen
    period_label = f"{period.start} to {period.end}" if period else None
    bands = thresholds.bands

    def measure(
        key: str,
        label: str,
        value: Decimal | float | None,
        unit: Unit,
        rationale: str,
        sources: list[Source],
        period: str | None = fiscal_year,
    ) -> Indicator:
        return Indicator(
            key=key,
            label=label,
            value=float(value) if value is not None else None,
            unit=unit,
            period=period,
            band=bands.missing["band"],
            rationale=rationale,
            sources=sources,
        )

    reasons: list[str] = []
    flags: list[str] = []

    def review(flag: str, reason: str) -> None:
        flags.append(flag)
        reasons.append(reason)

    ratio = None
    if vendor.source_conflict:
        review(
            "conflicting_parent_uei", "Confirm UEI parent changes and reconcile the group scope."
        )
    if shared_cik:
        review(
            "shared_candidate_cik",
            "Multiple ranked groups link to one issuer. Reconcile obligations before division.",
        )
    if not match.cik:
        if match.method == "manual_private":
            review("private_no_sec", "Obtain annual revenue under the review team's procedures.")
        else:
            review(
                "unverified_issuer", "Confirm which issuer, if any, reports for this vendor group."
            )
    elif period is None and not shared_cik:
        review("revenue_unavailable", revenue.reason)
    if vendor.net < ZERO:
        review(
            "negative_net_obligations", "Net deobligations make the concentration proxy unsuitable."
        )
    if period and vendor.net >= ZERO and not vendor.source_conflict and not shared_cik:
        ratio = vendor.net / period.value

    ratio_band = bands.assign(ratio, bands.dependency_high, bands.dependency_review)
    if ratio is None:
        ratio_rationale = (
            "The proxy requires comparable group data and an eligible, "
            "positive annual USD denominator."
        )
    elif bands.dependency_high.contains(ratio):
        ratio_rationale = bands.dependency_high.rationale
    elif bands.dependency_review.contains(ratio):
        ratio_rationale = bands.dependency_review.rationale
    else:
        ratio_rationale = "The proxy falls below the configured concentration review threshold."
    if ratio is not None and bands.dependency_review.contains(ratio):
        review(
            "potential_related_party_review",
            "Check for evidence of significant influence under SFFAS 47.",
        )
    if ratio is not None and ratio > 1:
        review(
            "proxy_above_one",
            "Validate scope and timing because the obligations proxy exceeds annual revenue.",
        )

    positive = sum(vendor.amounts.values(), ZERO)
    fixed, cost, unknown = (
        vendor.amounts[name] for name in ("fixed_price", "cost_reimbursement", "unknown")
    )
    other = vendor.amounts["other"] + unknown

    def share(amount: Decimal) -> Decimal | None:
        return amount / positive if positive else None

    cost_share = share(cost)
    high_cost = cost_share is not None and bands.cost_reimbursement_review.contains(
        float(cost_share)
    )
    if high_cost:
        review(
            "high_cost_reimbursement_share",
            "Inspect cost allowability and surveillance evidence for this mix.",
        )
    if unknown:
        review("pricing_unclassified", "Some positive obligations lack a recognized pricing type.")

    indicators = [
        measure(
            "agency_obligations",
            "Net agency obligations",
            vendor.net,
            "usd",
            "Sum of signed public prime contract actions funded by the subtier.",
            group_sources,
        ),
        measure(
            "annual_revenue",
            "Consolidated annual revenue",
            period.value if period else None,
            "usd",
            revenue.reason,
            revenue_sources,
            period_label,
        ),
        measure(
            "dependency_ratio",
            "Net obligations / annual revenue (screening proxy)",
            ratio,
            "ratio",
            ratio_rationale,
            group_sources + revenue_sources,
        ),
        measure(
            "fixed_price_share",
            "Fixed-price share",
            share(fixed),
            "ratio",
            "Share of positive obligation actions with fixed-price terms.",
            group_sources,
        ),
        measure(
            "cost_reimbursement_share",
            "Cost-reimbursement share",
            cost_share,
            "ratio",
            bands.cost_reimbursement_review.rationale
            if high_cost
            else "Share of positive obligation actions with cost-reimbursement terms.",
            group_sources,
        ),
        measure(
            "other_pricing_share",
            "Other or unknown share",
            share(other),
            "ratio",
            "Share of positive obligations with other or unclassified pricing.",
            group_sources,
        ),
        measure(
            "unknown_pricing_share",
            "Unclassified share",
            share(unknown),
            "ratio",
            "Pricing of unknown type counts in the other-or-unknown share.",
            group_sources,
        ),
        measure(
            "issuer_match_score",
            "Issuer match score",
            match.score,
            "ratio",
            match.explanation,
            match.sources,
        ),
    ]
    indicators[2].band = ratio_band
    indicators[4].band = bands.assign(cost_share, bands.cost_reimbursement_review)
    form = period.form.removesuffix("/A") if period else None
    filer_type = "private" if match.method == "manual_private" else "unknown"
    if form in {"10-K", "20-F"}:
        filer_type = "sec_10k" if form == "10-K" else "sec_20f"
    return VendorFinding(
        entity=EntityRef(
            name=vendor.name,
            cik=match.cik,
            uei=vendor.uei,
            filer_type=filer_type,
            parent=vendor.name if vendor.parent_reported else None,
        ),
        indicators=indicators,
        flags=flags,
        coverage=sum(indicator.value is not None for indicator in indicators) / len(indicators),
        generated_at=generated_at,
        rank=rank,
        group_key=vendor.key,
        match=match,
        action_count=vendor.actions,
        child_ueis=sorted(vendor.child_ueis),
        positive_pricing_usd=vendor.amounts,
        net_usd=vendor.net,
        gross_positive_usd=positive,
        deobligations_usd=vendor.deobligations,
        revenue=period,
        review_reasons=reasons,
    )
