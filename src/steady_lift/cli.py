"""Command line interface: steady-lift snapshot | dependency | visibility | site."""

from __future__ import annotations

import argparse
import importlib
import re
import sys
from collections.abc import Sequence
from pathlib import Path

from . import __version__

MODULE_NAMES = {
    "snapshot": "SL-A Partner Snapshot",
    "dependency": "SL-B Dependency Check",
    "visibility": "SL-C Visibility Bridge",
}
OFFLINE_HELP = "read only tests/fixtures and data/synthetic; output is byte-identical across runs"


def subtier_code(value: str) -> str:
    """USAspending subtier codes have four letters or digits, such as 97AS."""
    code = value.strip().upper()
    if re.fullmatch(r"[0-9A-Z]{4}", code) is None:
        raise argparse.ArgumentTypeError("a subtier code has four letters or digits, e.g. 97AS")
    return code


def positive_int(value: str) -> int:
    """Whole number of at least one."""
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("enter a whole number") from exc
    if number < 1:
        raise argparse.ArgumentTypeError("enter a number of at least 1")
    return number


def build_parser() -> argparse.ArgumentParser:
    """Return the argument parser with the four subcommands of the engineering standard."""
    parser = argparse.ArgumentParser(
        prog="steady-lift",
        description="Public-data prototypes for logistics partner review, vendor dependency "
        "screening and freight data quality.",
    )
    parser.add_argument("--version", action="version", version=f"steady-lift {__version__}")
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    snap = sub.add_parser("snapshot", help="SL-A Partner Snapshot for commercial carriers")
    snap.add_argument("--universe", type=Path, default=Path("data/universe/partners.csv"))
    snap.add_argument("--out", type=Path, default=Path("site/snapshot"))
    snap.add_argument("--offline", action="store_true", help=OFFLINE_HELP)

    dep = sub.add_parser("dependency", help="SL-B Dependency Check for federal vendors")
    dep.add_argument(
        "--agency-subtier",
        default="97AS",
        type=subtier_code,
        help="USAspending funding subtier code (97AS: Defense Logistics Agency)",
    )
    dep.add_argument(
        "--fiscal-year",
        type=int,
        default=None,
        help="federal fiscal year; default: the demo year offline, and live the latest year "
        "whose DoD contract actions are public",
    )
    dep.add_argument("--top", type=positive_int, default=50, help="vendor groups to rank")
    dep.add_argument("--out", type=Path, default=Path("site/dependency"))
    dep.add_argument("--offline", action="store_true", help=OFFLINE_HELP)
    dep.add_argument(
        "--cache-dir", type=Path, default=None, help="HTTP cache folder (default .cache/http)"
    )
    dep.add_argument("--overrides", type=Path, help="reviewed UEI-to-CIK CSV for a live run")
    dep.add_argument(
        "--compact-audit",
        action="store_true",
        help="export transactions only for ranked groups; rollups still cover every group",
    )

    vis = sub.add_parser("visibility", help="SL-C Visibility Bridge for freight milestones")
    source = vis.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--input",
        type=Path,
        help="milestone file: generic CSV, JSON or JSON Lines, TMS export, DCSA",
    )
    source.add_argument(
        "--generate", type=positive_int, metavar="N", help="write N synthetic shipments"
    )
    vis.add_argument("--seed", type=int, default=42, help="seed of the synthetic generator")
    vis.add_argument(
        "--out",
        type=Path,
        default=None,
        help="report folder (default site/visibility); with --generate the data folder "
        "(default data/synthetic)",
    )
    vis.add_argument(
        "--format",
        choices=("csv", "json", "jsonl", "tms", "dcsa"),
        help="input format if not detected",
    )
    vis.add_argument("--feed", help="feed name for rows without source_system (default: file name)")
    vis.add_argument(
        "--as-of",
        help="report cutoff in UTC, e.g. 2026-11-30T12:00:00Z (default: the synthetic batch "
        "metadata, else now)",
    )
    vis.add_argument("--offline", action="store_true", help=OFFLINE_HELP)

    site = sub.add_parser("site", help="build site/index.html linking the three modules")
    site.add_argument("--out", type=Path, default=Path("site"))
    site.add_argument(
        "--include-live",
        action="store_true",
        help="accept live and customer runs, for a private bundle; without it the index "
        "takes synthetic offline demos only",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line interface and return the exit code."""
    args = build_parser().parse_args(argv)
    if args.command == "site":
        from .core.render import PublicationError, build_site

        try:
            path = build_site(args.out, include_live=args.include_live)
        except PublicationError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        print(f"wrote {path}")
        return 0
    module = importlib.import_module(f"steady_lift.{args.command}")
    run = getattr(module, "run", None)
    if run is None:
        print(f"{MODULE_NAMES[args.command]} is not part of this build yet.", file=sys.stderr)
        return 2
    return int(run(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
