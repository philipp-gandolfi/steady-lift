"""SL-B Dependency Check: vendor groups whose public revenue leans on one agency's obligations."""

from __future__ import annotations

import argparse
import dataclasses
import logging
import os
import shutil
import sys
from datetime import date, timedelta
from decimal import DecimalException
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile

from steady_lift.core import repo_root
from steady_lift.core.http import FetchError

OUTPUTS = (
    "findings.json",
    "findings.csv",
    "audit_trail.csv",
    "methodology-dependency.md",
    "index.html",
)


def current_fiscal_year(today: date | None = None) -> int:
    """Federal fiscal years start on October 1."""
    today = today or date.today()
    return today.year + int(today.month >= 10)


def latest_published_fiscal_year(delay_days: int, today: date | None = None) -> int:
    """The latest fiscal year that ended at least delay_days ago, so its DoD actions are public."""
    today = today or date.today()
    year = current_fiscal_year(today) - 1
    while today - date(year, 9, 30) < timedelta(days=delay_days):
        year -= 1
    return year


def window_notice(year: int, delay_days: int, today: date | None = None) -> str | None:
    """Warn when DoD actions of the chosen fiscal year may not all be public yet."""
    today = today or date.today()
    if today - date(year, 9, 30) >= timedelta(days=delay_days):
        return None
    return (
        f"FY{year} may be incomplete: DoD contract actions become public about 90 days after "
        "signature, so recent months can still grow."
    )


def _check(args: argparse.Namespace, user_agent_env: str) -> None:
    if not 2001 <= args.fiscal_year <= current_fiscal_year():
        raise ValueError("Enter a fiscal year from 2001 through the current federal fiscal year")
    if args.offline and args.overrides:
        raise ValueError("The offline run uses only the supplied synthetic mapping")
    if not args.offline and "@" not in os.environ.get(user_agent_env, ""):
        raise ValueError(
            f"Set {user_agent_env} to your organization and a contact email before a live run; "
            "SEC EDGAR requires it"
        )


def build(args: argparse.Namespace, root: Path) -> int:
    """Acquire or replay the inputs, score the vendor groups and write five files."""
    from steady_lift.core.http import HttpClient, utc_now

    from .api import SECAPI, load_sources
    from .config import load_thresholds
    from .matching import load_overrides
    from .output import write_outputs
    from .pipeline import Fixtures, analyze, prepare_live

    settings = load_sources(root / "config" / "sources.yaml")
    cutoffs = load_thresholds(root / "config" / "thresholds.yaml")
    delay = settings.downloads["publication_delay_days"]
    client = HttpClient(root=root, cache_dir=args.cache_dir) if not args.offline else None
    if args.fiscal_year is None:
        args.fiscal_year = (
            Fixtures(root, settings).meta["year"]
            if client is None
            else latest_published_fiscal_year(delay)
        )
    _check(args, client.user_agent_env if client else "SL_USER_AGENT")
    out: Path = args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".steady-lift-", dir=out.parent) as temp:
        stage = Path(temp)
        keys = stage / "transaction_keys.sqlite"
        if client is None:
            fixtures = Fixtures(root, settings)
            run = fixtures.run(args.agency_subtier, args.fiscal_year, args.top)
            result = analyze(run, fixtures.load, fixtures.overrides(), settings, cutoffs, keys)
        else:
            overrides = load_overrides(
                args.overrides or root / "data" / "universe" / "dependency_overrides.csv",
                utc_now(),
                require_review_date=True,
            )
            with client:
                run = prepare_live(
                    settings, client, args.agency_subtier, args.fiscal_year, args.top
                )
                run = dataclasses.replace(run, notice=window_notice(args.fiscal_year, delay))
                result = analyze(
                    run, SECAPI(client, settings).load, overrides, settings, cutoffs, keys
                )
        write_outputs(
            stage, root, run, result, settings.contract_pricing, full_audit=not args.compact_audit
        )
        shutil.copyfile(
            root / "docs" / "methodology-dependency.md", stage / "methodology-dependency.md"
        )
        out.mkdir(parents=True, exist_ok=True)
        for name in OUTPUTS:
            (stage / name).replace(out / name)
    return len(result.findings)


def run(args: argparse.Namespace) -> int:
    """Command line entry point: steady-lift dependency."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    try:
        count = build(args, repo_root())
    except (FetchError, ValueError, KeyError, OSError, DecimalException, BadZipFile) as exc:
        print(f"steady-lift dependency: {exc}", file=sys.stderr)
        return 1
    mode = "offline" if args.offline else "live"
    print(f"Wrote {count} {mode} vendor groups to {args.out}")
    return 0
