"""Measure an end-to-end synthetic dependency run without contacting public APIs."""

import argparse
import csv
import platform
import random
import statistics
import string
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

from steady_lift.core import repo_root
from steady_lift.core.machine import hardware, peak_memory_mib
from steady_lift.core.provenance import Source
from steady_lift.core.render import write_json
from steady_lift.dependency.api import AWARD_FIELDS, Agency, Archive, SourceSettings, load_sources
from steady_lift.dependency.config import load_thresholds
from steady_lift.dependency.output import write_outputs
from steady_lift.dependency.pipeline import EDGARLoader, Run, analyze, fiscal_window

STAMP = "2026-12-04T12:00:00Z"
SEED = 2025


def synthetic_batch(folder: Path, size: int, settings: SourceSettings) -> tuple[Run, EDGARLoader]:
    """Construct a deterministic, provider-shaped workflow with three actions per vendor."""
    rng = random.Random(SEED)
    start, end = fiscal_window(2025)
    address = settings.endpoints["award_submit"]
    scope = Source(
        dataset="Synthetic benchmark",
        url=address,
        retrieved_at=STAMP,
        note=f"Generated {size} fictional vendors with seed {SEED}.",
    )
    agency = Agency("97AS", "Defense Logistics Agency", "Department of Defense", scope)
    inputs = folder / "synthetic_benchmark.csv"
    tickers: dict[str, Any] = {}
    submissions: dict[str, Any] = {}
    facts: dict[str, Any] = {}
    labels = [("J", "FIRM FIXED PRICE"), ("U", "COST PLUS FIXED FEE"), ("Y", "TIME AND MATERIALS")]
    with inputs.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(AWARD_FIELDS)
        for index in range(size):
            uei = f"SLB{index:09d}"
            cik = f"{9800000000 + index:010d}"
            stem = "".join(rng.choices(string.ascii_uppercase, k=12))
            name = f"Example {stem} Manufacturing Inc."
            ledger_name = name.replace("Manufacturing", "Manufacturng") if index % 10 == 0 else name
            ticker = {"cik_str": int(cik), "ticker": f"X{index}", "title": name}
            tickers[str(index)] = ticker
            accession = f"{cik}-25-{index:06d}"
            submissions[cik] = {
                "cik": cik,
                "name": name,
                "filings": {
                    "recent": {"accessionNumber": [accession], "primaryDocument": ["synthetic.htm"]}
                },
            }
            annual_fact = {
                "start": str(start),
                "end": str(end),
                "filed": "2025-11-30",
                "val": 1000000 + index * 3000,
                "form": "10-K",
                "accn": accession,
            }
            facts[cik] = {
                "cik": cik,
                "facts": {"us-gaap": {"Revenues": {"units": {"USD": [annual_fact]}}}},
            }
            for action, (code, label) in enumerate(labels, start=1):
                magnitude = rng.randrange(200, 10000000)
                if action == 3 and index % 4 == 0:
                    magnitude = -magnitude
                writer.writerow(
                    [
                        f"SYNTHETIC-{index}-{action}",
                        "2025-03-14",
                        "97AS",
                        uei,
                        ledger_name,
                        uei,
                        ledger_name,
                        magnitude,
                        code,
                        label,
                        "false",
                        "Corporate Entity",
                    ]
                )

    def load(dataset: str, cik: str = "") -> tuple[dict[str, Any], Source]:
        raw = (
            tickers
            if dataset == "tickers"
            else {"submissions": submissions, "facts": facts}[dataset][cik]
        )
        source = Source(
            dataset=f"Synthetic SEC EDGAR {dataset}",
            url=settings.endpoints["sec_" + dataset].split("{", 1)[0].removesuffix("CIK"),
            retrieved_at=STAMP,
            note=f"Generated fictional benchmark input{f', CIK {cik}' if cik else ''}.",
        )
        return raw, source

    run = Run(agency, start, end, STAMP, True, size, [Archive(inputs, scope, start, end, 3 * size)])
    return run, load


def main(argv: list[str] | None = None) -> int:
    """Write timing and completeness metrics for repeated synthetic runs."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vendors", type=int, default=5000)
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    if not 1 <= args.vendors <= 100000 or args.repeat < 1:
        parser.error("Vendors must be between 1 and 100000 and repeat must be positive")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    root = repo_root()
    settings = load_sources(root / "config/sources.yaml")
    cutoffs = load_thresholds(root / "config/thresholds.yaml")
    rows: list[dict[str, Any]] = []
    for index in range(args.repeat):
        with TemporaryDirectory(prefix=".dependency-benchmark-", dir=args.out.parent) as temp:
            stage = Path(temp)
            started = perf_counter()
            run, load = synthetic_batch(stage, args.vendors, settings)
            inputs_ready = perf_counter()
            result = analyze(run, load, {}, settings, cutoffs, stage / "keys.sqlite")
            scored = perf_counter()
            write_outputs(stage, root, run, result, settings.contract_pricing, full_audit=True)
            finished = perf_counter()
            if len(result.findings) != args.vendors:
                raise RuntimeError("Benchmark returned fewer vendor records than it generated")
            rows.append(
                {
                    "run": index + 1,
                    "generate_seconds": round(inputs_ready - started, 3),
                    "rollup_match_score_seconds": round(scored - inputs_ready, 3),
                    "export_seconds": round(finished - scored, 3),
                    "total_seconds": round(finished - started, 3),
                    "groups": result.totals.vendor_count,
                    "transactions": result.totals.input_count,
                    "issuer_matches": sum(item.match.cik is not None for item in result.findings),
                    "fuzzy_matches": sum(
                        item.match.method == "fuzzy_name" for item in result.findings
                    ),
                    "peak_memory_mib": peak_memory_mib(),
                    "outputs_bytes": sum(
                        (stage / name).stat().st_size
                        for name in (
                            "index.html",
                            "findings.json",
                            "findings.csv",
                            "audit_trail.csv",
                        )
                    ),
                }
            )
    write_json(
        args.out,
        {
            "python": platform.python_version(),
            "hardware": hardware(),
            "seed": SEED,
            "offline": True,
            "vendors": args.vendors,
            "runs": rows,
            "median_synthetic_total_seconds": statistics.median(
                row["total_seconds"] for row in rows
            ),
        },
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
