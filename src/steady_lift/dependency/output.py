"""Generate a standalone demo and auditor-ready data exports."""

import json
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from steady_lift import __version__
from steady_lift.core.provenance import Source
from steady_lift.core.render import (
    DISCLAIMER,
    environment,
    prose_date,
    write_csv,
    write_json,
    write_text,
)
from steady_lift.dependency.awards import classify
from steady_lift.dependency.pipeline import Analysis, Run
from steady_lift.dependency.scoring import VendorFinding

FINDING_FIELDS = [
    "rank",
    "group_key",
    "vendor",
    "parent_uei",
    "cik",
    "review_status",
    "review_reasons",
    "match_method",
    "match_score",
    "candidate_cik",
    "runner_up_cik",
    "runner_up_score",
    "flags",
    "coverage",
    "key",
    "label",
    "value",
    "unit",
    "period",
    "band",
    "rationale",
    "sources",
]
FLAG_LABELS = {
    "conflicting_parent_uei": "Parent UEI conflict",
    "shared_candidate_cik": "Shared issuer candidate",
    "private_no_sec": "Private company · public filing revenue unavailable",
    "unverified_issuer": "Issuer not confirmed",
    "revenue_unavailable": "Revenue unavailable",
    "negative_net_obligations": "Net deobligations",
    "potential_related_party_review": "Potential \u2013 review",
    "proxy_above_one": "Ratio above 100% · verify scope and periods",
    "high_cost_reimbursement_share": "High cost-reimbursement mix",
    "pricing_unclassified": "Pricing type unknown",
}
AUDIT_FIELDS = [
    "record_type",
    "group_key",
    "record_id",
    "dataset",
    "source_url",
    "retrieved_at",
    "note",
    "details_json",
]


def mode(run: Run) -> str:
    """Name the run the same way in every module: offline (synthetic fixtures) or live."""
    return "offline" if run.offline else "live"


def flag_label(flag: str) -> str:
    """Plain-language label for a flag code; exports keep the code itself."""
    return FLAG_LABELS.get(flag, flag.replace("_", " "))


def _json_cell(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, allow_nan=False)


def _status(finding: VendorFinding) -> str:
    return "Needs human review" if finding.review_reasons else "No review trigger"


def _finding_rows(findings: list[VendorFinding]) -> Iterator[dict[str, Any]]:
    for finding in findings:
        for indicator in finding.indicators:
            row = indicator.model_dump(exclude={"sources"})
            yield {
                **row,
                "rank": finding.rank,
                "group_key": finding.group_key,
                "vendor": finding.entity.name,
                "parent_uei": finding.entity.uei,
                "cik": finding.entity.cik,
                "review_status": _status(finding),
                "review_reasons": " | ".join(finding.review_reasons),
                "match_method": finding.match.method,
                "match_score": finding.match.score,
                "candidate_cik": finding.match.candidate_cik,
                "runner_up_cik": finding.match.runner_up_cik,
                "runner_up_score": finding.match.runner_up_score,
                "flags": " | ".join(finding.flags),
                "coverage": finding.coverage,
                "sources": _json_cell([source.model_dump() for source in indicator.sources]),
            }


def _audit_row(
    kind: str, key: str, record_id: str, source: Source, details: dict[str, Any]
) -> dict[str, Any]:
    return {
        "record_type": kind,
        "group_key": key,
        "record_id": record_id,
        "dataset": source.dataset,
        "source_url": source.url,
        "retrieved_at": source.retrieved_at,
        "note": source.note,
        "details_json": _json_cell(details),
    }


def audit_rows(
    run: Run, analysis: Analysis, pricing: dict[str, list[str]], full: bool
) -> Iterable[dict[str, Any]]:
    """Stream raw case evidence, source locators, rollups and every scored observation."""
    selected = {finding.group_key for finding in analysis.findings}
    yield _audit_row(
        "run",
        "",
        f"FY{run.end.year}",
        run.agency.source,
        {
            "agency_subtier": run.agency.code,
            "agency": run.agency.name,
            "start": run.start,
            "end": run.end,
            "generated_at": run.generated_at,
            "mode": mode(run),
            "top_requested": run.top,
            "audit_scope": "all included actions"
            if full
            else "ranked case actions; all group totals",
            "input_rows": analysis.totals.input_count,
            "excluded_rows": analysis.totals.excluded_count,
            "vendor_groups": analysis.totals.vendor_count,
            **analysis.totals.totals,
            "thresholds": analysis.thresholds.model_dump(mode="json"),
            "notice": DISCLAIMER,
        },
    )
    for archive in run.archives:
        yield _audit_row(
            "transaction_batch",
            "",
            str(archive.start),
            archive.source,
            {
                "start": archive.start,
                "end": archive.end,
                "funding_subtier": run.agency.code,
                "provider_rows": archive.expected_rows,
                "award_type_codes": ["A", "B", "C", "D"],
            },
        )
    for rank, group in enumerate(analysis.totals.groups, start=1):
        sources = list(group.sources.values())
        yield _audit_row(
            "vendor_rollup",
            group.key,
            str(rank),
            sources[0],
            {
                "rank": rank,
                "name": group.name,
                "group_key": group.key,
                "net_usd": group.net,
                "deobligations_usd": group.deobligations,
                "positive_usd_by_pricing": group.amounts,
                "action_count": group.actions,
                "child_ueis": sorted(group.child_ueis),
                "ambiguous_scope": group.ambiguous_scope,
                "parent_name_counts": group.parent_names,
                "recipient_name_counts": group.recipient_names,
                "sources": [source.model_dump() for source in sources],
            },
        )
    for action in run.actions():
        if action.excluded or (not full and action.group_key not in selected):
            continue
        yield _audit_row(
            "action",
            action.group_key,
            action.key,
            action.source,
            {
                "action_date": action.day,
                "funding_subtier": action.code,
                "recipient_name": action.recipient_name,
                "recipient_uei": action.recipient_uei,
                "reported_parent_name": action.parent_name,
                "reported_parent_uei": action.parent_uei,
                "organizational_type": action.organizational_type,
                "sole_proprietorship": action.sole_proprietorship,
                "federal_action_obligation": action.amount,
                "pricing_code": action.pricing_code,
                "pricing_description": action.pricing_label,
                "pricing_bucket": classify(action.pricing_code, action.pricing_label, pricing),
                "positive_mix_weight_usd": max(action.amount, 0),
            },
        )
    for finding, revenue in zip(analysis.findings, analysis.revenues, strict=True):
        key = finding.group_key
        yield _audit_row(
            "issuer_match",
            key,
            finding.match.candidate_cik or "",
            finding.match.sources[0],
            finding.match.model_dump(mode="json"),
        )
        for fact in revenue.facts:
            yield _audit_row(
                "revenue_fact", key, fact.accession, revenue.source, fact.model_dump(mode="json")
            )
        for indicator in finding.indicators:
            for source in indicator.sources:
                yield _audit_row(
                    "indicator",
                    key,
                    indicator.key,
                    source,
                    {
                        **indicator.model_dump(mode="json", exclude={"sources"}),
                        "net_obligations_usd": finding.net_usd,
                        "gross_positive_usd": finding.gross_positive_usd,
                        "selected_revenue_usd": finding.revenue.value if finding.revenue else None,
                        "review_status": _status(finding),
                        "review_reasons": finding.review_reasons,
                    },
                )


def _currency(value: float) -> str:
    """Whole dollars for reading; exports keep the exact amounts."""
    amount = f"${abs(value):,.0f}"
    return amount if value >= 0 else "\u2212" + amount


def value_label(indicator: Any) -> str:
    """Format dollars and ratios while retaining a plain-text missing label."""
    value = indicator.value
    if value is None:
        return "Data unavailable"
    if indicator.unit == "usd":
        return _currency(value)
    if indicator.key == "issuer_match_score":
        return f"{value:.3f}"
    if indicator.unit == "ratio":
        return f"{value:.1%}"
    return str(value)


def unique_sources(finding: VendorFinding) -> list[Source]:
    """Collect each record's distinct provenance entries for its detail card."""
    sources = {}
    for indicator in finding.indicators:
        for source in indicator.sources:
            sources[source.dataset, source.url, source.note] = source
    return list(sources.values())


def render_index(out: Path, root: Path, run: Run, analysis: Analysis) -> None:
    """Render the standalone HTML dashboard on the shared page shell."""
    jinja = environment(root)
    jinja.globals.update(
        run_date=run.generated_at[:10],
        data_window=f"Federal FY{run.end.year}, {prose_date(run.start)} to {prose_date(run.end)}",
        mode=mode(run),
    )
    jinja.filters["value_label"] = value_label
    jinja.filters["flag_label"] = flag_label
    cards = [
        (item, {indicator.key: indicator for indicator in item.indicators}, unique_sources(item))
        for item in analysis.findings
    ]
    reviewers = [item for item in analysis.findings if item.review_reasons]
    content = jinja.get_template("dependency/index.html").render(
        run=run,
        cards=cards,
        review_queue=reviewers,
        full_vendor_count=analysis.totals.vendor_count,
        method=analysis.thresholds,
        method_link="#method",
    )
    write_text(out, content)


def write_outputs(
    out: Path,
    root: Path,
    run: Run,
    analysis: Analysis,
    pricing: dict[str, list[str]],
    *,
    full_audit: bool,
) -> None:
    """Write four complete artifacts to the staging directory supplied by the caller."""
    render_index(out / "index.html", root, run, analysis)
    write_json(
        out / "findings.json",
        {
            "schema_version": "1.0",
            "notice": DISCLAIMER,
            "agency": run.agency.code,
            "agency_name": run.agency.name,
            "agency_source": run.agency.source.model_dump(),
            "mode": mode(run),
            "generated_at": run.generated_at,
            "federal_fiscal_year": run.end.year,
            "data_notice": run.notice,
            "window": {"start": run.start.isoformat(), "end": run.end.isoformat()},
            "thresholds": analysis.thresholds.model_dump(mode="json"),
            "version": __version__,
            "findings": [item.model_dump(mode="json") for item in analysis.findings],
            "review_queue": [
                {
                    "rank": item.rank,
                    "group_key": item.group_key,
                    "status": _status(item),
                    "potential": "potential_related_party_review" in item.flags,
                    "reasons": item.review_reasons,
                }
                for item in analysis.findings
                if item.review_reasons
            ],
        },
    )
    write_csv(
        out / "findings.csv",
        FINDING_FIELDS,
        _finding_rows(analysis.findings),
        disclaimer=DISCLAIMER,
    )
    write_csv(
        out / "audit_trail.csv",
        AUDIT_FIELDS,
        audit_rows(run, analysis, pricing, full_audit),
        disclaimer=DISCLAIMER,
    )
