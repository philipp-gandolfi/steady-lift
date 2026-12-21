"""Measure a Visibility Bridge batch end to end: generate, normalize, measure and write.

python -m steady_lift.visibility.benchmark --events 1000000 --out docs/benchmark-visibility.json
"""

from __future__ import annotations

import argparse
import platform
import statistics
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

from steady_lift.core import repo_root
from steady_lift.core.machine import hardware, peak_memory_mib
from steady_lift.core.provenance import Source
from steady_lift.core.render import write_json

from .config import load_settings
from .generator import AS_OF, FILES, ReplaySpec, write_batch
from .output import write_outputs
from .pipeline import assess, ingest, stamp

SEED = 42
ROWS_PER_SHIPMENT = 6.2  # slightly below the measured average, so a batch reaches the target


def run_once(root: Path, folder: Path, shipments: int) -> dict[str, Any]:
    """One measured run in a scratch folder."""
    started = perf_counter()
    counts = write_batch(folder, ReplaySpec(shipments=shipments, seed=SEED), formats=("csv",))
    generated = perf_counter()
    settings = load_settings(root)
    out = folder / "out"
    out.mkdir()
    path = folder / FILES["csv"]
    with (out / "events_normalized.jsonl").open("w", encoding="utf-8", newline="\n") as sink:
        batch = ingest(path, settings, root, sink)
    normalized = perf_counter()
    source = Source(
        dataset="Synthetic benchmark feed",
        url=path.name,
        retrieved_at=stamp(AS_OF.timestamp()),
        note=f"seed {SEED}, {counts['rows']} rows",
    )
    assessment = assess(batch, AS_OF.timestamp(), settings, source)
    measured = perf_counter()
    write_outputs(out, root, batch, assessment, settings, offline=True, synthetic=True)
    finished = perf_counter()
    return {
        "rows": batch.rows,
        "events": batch.events,
        "rejected_rows": len(batch.rejections),
        "shipments": len(batch.logs),
        "generate_seconds": round(generated - started, 3),
        "normalize_seconds": round(normalized - generated, 3),
        "measure_seconds": round(measured - normalized, 3),
        "write_seconds": round(finished - measured, 3),
        "report_seconds": round(finished - generated, 3),
        "events_per_second": round(batch.rows / (finished - generated)),
        "peak_memory_mib": peak_memory_mib(),
        "outputs_bytes": sum(item.stat().st_size for item in out.iterdir()),
    }


def main(argv: list[str] | None = None) -> int:
    """Run the benchmark and write the measurements as JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--events", type=int, default=1_000_000)
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if not 1_000 <= args.events <= 3_000_000 or args.repeat < 1:
        parser.error("events must be between 1,000 and 3,000,000 and repeat positive")
    root = repo_root()
    shipments = max(1, round(args.events / ROWS_PER_SHIPMENT))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    runs = []
    for index in range(args.repeat):
        with TemporaryDirectory(prefix=".visibility-benchmark-", dir=args.out.parent) as temp:
            runs.append({"run": index + 1, **run_once(root, Path(temp), shipments)})
    write_json(
        args.out,
        {
            "python": platform.python_version(),
            "hardware": hardware(),
            "seed": SEED,
            "offline": True,
            "shipments": shipments,
            "runs": runs,
            "median_report_seconds": statistics.median(run["report_seconds"] for run in runs),
            "note": "report_seconds covers reading, normalizing, measuring and writing all "
            "outputs; generating the synthetic file is timed separately.",
        },
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
