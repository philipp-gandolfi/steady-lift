"""UN/LOCODE reference list: a small extract in the repository and a helper to build a larger one.

The full code list is published by UNECE (https://unlocode.unece.org/publications/). Download a
release, unpack its CSV parts and run, for example:

    python -m steady_lift.visibility.locations Part1.csv Part2.csv Part3.csv \
        --code USSAV --code DEBRV --out data/reference/unlocode_extract.csv

Pass --all instead of --code to keep every active location.
"""

from __future__ import annotations

import argparse
import csv
from collections.abc import Sequence
from pathlib import Path

from .checks import location_id

HEADER = ["location_code", "name", "source_url"]
PUBLICATIONS = "https://unlocode.unece.org/publications/"


def read_reference(path: Path) -> frozenset[str]:
    """Codes of the reference extract. Raises ValueError for a malformed file."""
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != HEADER:
            raise ValueError(f"{path.name}: expected the columns {', '.join(HEADER)}")
        codes = [row["location_code"] for row in reader]
    if not codes or any(location_id(code) != code for code in codes):
        raise ValueError(f"{path.name}: every row needs a canonical five-character UN/LOCODE")
    if len(set(codes)) != len(codes):
        raise ValueError(f"{path.name}: duplicate UN/LOCODE")
    return frozenset(codes)


def extract(
    parts: Sequence[Path], wanted: set[str] | None, out: Path, encoding: str = "utf-8-sig"
) -> int:
    """Copy selected (or all) active locations from UNECE's 12-field CSV parts."""
    names: dict[str, str] = {}
    for part in parts:
        with part.open(encoding=encoding, newline="") as stream:
            for row in csv.reader(stream):
                if not row:
                    continue
                if len(row) != 12:
                    raise ValueError(f"{part.name}: expected UNECE's 12-field CSV layout")
                if row[0].strip().upper() == "X":  # marked for deletion
                    continue
                code = location_id(row[1].strip() + row[2].strip())
                if code is None or (wanted is not None and code not in wanted):
                    continue
                if code in names:
                    raise ValueError(f"{part.name}: duplicate code {code}")
                names[code] = row[3].strip()
    if wanted is not None and wanted - names.keys():
        raise ValueError("not found in the parts: " + ", ".join(sorted(wanted - names.keys())))
    with out.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(HEADER)
        writer.writerows((code, names[code], PUBLICATIONS) for code in sorted(names))
    return len(names)


def main(argv: Sequence[str] | None = None) -> int:
    """Command line entry point."""
    parser = argparse.ArgumentParser(description="Build a UN/LOCODE extract from UNECE CSV parts")
    parser.add_argument("parts", type=Path, nargs="+")
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--code", action="append", help="UN/LOCODE to keep, e.g. USSAV")
    choice.add_argument("--all", action="store_true", help="keep every active location")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--encoding", default="utf-8-sig")
    args = parser.parse_args(argv)
    wanted = None if args.all else {code.upper() for code in args.code}
    if wanted and any(location_id(code) != code for code in wanted):
        parser.error("give canonical five-character codes such as USSAV")
    try:
        count = extract(args.parts, wanted, args.out, args.encoding)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"Wrote {count} locations to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
