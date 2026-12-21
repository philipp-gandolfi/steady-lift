"""SL-C Visibility Bridge: normalize carrier milestones and measure the quality of each feed."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from steady_lift.core import repo_root
from steady_lift.core.provenance import Source

SYNTHETIC_DIRS = (Path("data") / "synthetic", Path("tests") / "fixtures")
OUTPUTS = (
    "events_normalized.jsonl",
    "quality.json",
    "quality.csv",
    "findings.json",
    "findings.csv",
    "index.html",
    "method.html",
    "visibility-mapping.md",
)


def parse_as_of(text: str) -> datetime:
    """UTC cutoff from RFC 3339 text."""
    from .checks import utc_time

    return utc_time(text)


def _sidecar(path: Path) -> dict | None:
    from .generator import METADATA

    meta = path.parent / METADATA
    if not meta.is_file():
        return None
    data = json.loads(meta.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else None


def _inside(path: Path, root: Path) -> bool:
    resolved = path.resolve()
    return any(resolved.is_relative_to((root / folder).resolve()) for folder in SYNTHETIC_DIRS)


def generate(args: argparse.Namespace, root: Path) -> int:
    from .generator import ReplaySpec, write_batch

    spec = ReplaySpec(shipments=args.generate, seed=args.seed)
    out = args.out or root / "data" / "synthetic"
    counts = write_batch(out, spec)
    print(f"Wrote {counts['shipments']} fictional shipments ({counts['rows']} rows) to {out}")
    return 0


def report(args: argparse.Namespace, root: Path) -> int:
    from .config import load_settings
    from .output import write_outputs
    from .pipeline import assess, ingest, stamp

    path: Path = args.input
    meta = _sidecar(path)
    synthetic = meta is not None
    if args.offline and not _inside(path, root):
        raise ValueError("offline runs read data/synthetic or tests/fixtures only")
    if args.as_of:
        as_of = parse_as_of(args.as_of)
    elif meta and meta.get("as_of"):
        as_of = parse_as_of(str(meta["as_of"]))
    elif args.offline:
        raise ValueError("an offline run needs --as-of or synthetic_replay.json beside the input")
    else:
        as_of = datetime.now(UTC).replace(microsecond=0)
    settings = load_settings(root)
    out: Path = args.out or Path("site/visibility")
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".steady-lift-", dir=out.parent) as temp:
        stage = Path(temp)
        with (stage / "events_normalized.jsonl").open("w", encoding="utf-8", newline="\n") as sink:
            batch = ingest(path, settings, root, sink, fmt=args.format, feed=args.feed)
        if not batch.logs and not batch.rejections:
            raise ValueError(f"{path.name}: no milestone rows")
        source = Source(
            dataset=("Synthetic " if synthetic else "") + f"milestone feed {path.name}",
            url=path.name,
            retrieved_at=stamp(as_of.timestamp()),
            note=f"{batch.fmt} file, {batch.rows} rows, SHA-256 {batch.sha256}",
        )
        assessment = assess(batch, as_of.timestamp(), settings, source)
        write_outputs(
            stage, root, batch, assessment, settings, offline=args.offline, synthetic=synthetic
        )
        out.mkdir(parents=True, exist_ok=True)
        for name in OUTPUTS:
            shutil.move(str(stage / name), out / name)
    feeds = len(assessment.feeds)
    print(
        f"Wrote {len(assessment.shipments)} shipments in {feeds} feed{'s' if feeds != 1 else ''} "
        f"to {out}"
    )
    return 0


def run(args: argparse.Namespace) -> int:
    """Command line entry point: steady-lift visibility."""
    root = repo_root()
    try:
        return generate(args, root) if args.generate is not None else report(args, root)
    except (ValueError, OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        print(f"steady-lift visibility: {exc}", file=sys.stderr)
        return 1
