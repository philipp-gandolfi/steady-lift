"""Command line entry point. Keep one command that shows the result in under a minute."""

import argparse

from example_project import __version__


def run(scenario: str) -> str:
    """Return the report for one scenario. Replace with the real logic."""
    return f"example-project {__version__} · scenario: {scenario} · OK (MODEL data)"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="example-project")
    parser.add_argument("--scenario", default="regular", help="which model case to run")
    args = parser.parse_args(argv)
    print(run(args.scenario))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
