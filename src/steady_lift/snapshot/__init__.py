"""SL-A Partner Snapshot: dated, source-linked review records for commercial carriers."""

from __future__ import annotations

import argparse
import logging
import sys

from steady_lift.core import repo_root
from steady_lift.core.http import FetchError, user_agent_problem


def run(args: argparse.Namespace) -> int:
    """Build the portfolio and write the pages and exports."""
    from .pipeline import build
    from .report import render

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    root = repo_root()
    if not args.offline and not args.universe.is_file():
        print(
            f"steady-lift snapshot: no seed list at {args.universe}. This public repository ships "
            "no lists of real companies; see data/universe/README.md.",
            file=sys.stderr,
        )
        return 1
    problem = None if args.offline else user_agent_problem(root)
    if problem:
        print(f"steady-lift snapshot: {problem}", file=sys.stderr)
        return 1
    try:
        portfolio = build(root, args.universe, args.out / "findings.json", args.offline)
        render(portfolio, root, args.out)
    except (FetchError, ValueError, OSError) as exc:
        print(f"steady-lift snapshot: {exc}", file=sys.stderr)
        return 1
    print(f"Wrote {len(portfolio.findings)} {portfolio.mode} partner reports to {args.out}")
    return 0
