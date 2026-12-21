"""Keep the companies in the private seed lists out of every public file.

The seed lists exist only in the private repository, so these tests run there and are
skipped everywhere else. They search every file of the checkout, except the private
lists themselves and generated output, for each listed name, its first two words, each
listed identifier and award number, and each short form or ticker in the private file
``data/universe/leak_terms.txt``.
"""

import csv
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SEEDS = ROOT / "data" / "universe"
SEED_FILES = ("partners.csv", "identities.csv", "capacity.csv")
TERMS_FILE = "leak_terms.txt"
SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    ".cache",
    "site",
    "build",
    "dist",
    "node_modules",
    "htmlcov",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
}
LEGAL_FORMS = {
    "inc",
    "incorporated",
    "llc",
    "lp",
    "llp",
    "co",
    "corp",
    "corporation",
    "company",
    "ltd",
    "limited",
    "plc",
    "sa",
    "ag",
    "gmbh",
    "holding",
    "holdings",
}
AWARD = re.compile(r"\b[A-Z]{2,6}\d{2}[A-Z0-9]{4,12}\b")

pytestmark = pytest.mark.skipif(
    not (SEEDS / "partners.csv").is_file(),
    reason="lists of real companies live in the private repository",
)


def normalize(text: str) -> str:
    """Lower-case text and reduce every run of other characters to one space."""
    return " " + " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower()).split()) + " "


def name_patterns(name: str) -> set[str]:
    """Return the name without its legal form, and its first two words."""
    words = normalize(name).split()
    while words and words[-1] in LEGAL_FORMS:
        words.pop()
    if not words:
        return set()
    return {" ".join(words), " ".join(words[:2])}


def exact(term: str) -> re.Pattern[str]:
    """Match a term case-sensitively as a whole word, with any whitespace inside."""
    body = r"\s+".join(re.escape(part) for part in term.split())
    return re.compile(rf"(?<![A-Za-z0-9]){body}(?![A-Za-z0-9])")


def seed_terms() -> tuple[set[str], dict[str, re.Pattern[str]]]:
    """Collect normalized names and exact patterns from every private list present."""
    names: set[str] = set()
    exacts: dict[str, re.Pattern[str]] = {}
    for file_name in SEED_FILES:
        path = SEEDS / file_name
        if not path.is_file():
            continue
        with path.open(encoding="utf-8", newline="") as stream:
            for row in csv.DictReader(stream):
                for column in ("name", "parent"):
                    names |= name_patterns(row.get(column) or "")
                for column in ("cik", "parent_cik", "uei"):
                    value = (row.get(column) or "").strip()
                    if value:
                        exacts[value] = exact(value)
                        short = value.lstrip("0")
                        if value.isdigit() and len(short) >= 5:
                            exacts[short] = re.compile(rf"(?<!\d){short}(?!\d)")
                for award in AWARD.findall(row.get("notes") or ""):
                    exacts[award] = exact(award)
    terms = SEEDS / TERMS_FILE
    if terms.is_file():
        for line in terms.read_text(encoding="utf-8").splitlines():
            term = line.split("#", 1)[0].strip()
            if term:
                exacts[term] = exact(term)
    return names, exacts


def public_files() -> Iterator[Path]:
    """Yield every text file in the checkout except the private lists and generated output."""
    private = {SEEDS / name for name in (*SEED_FILES, TERMS_FILE)}
    for path in sorted(ROOT.rglob("*")):
        relative = path.relative_to(ROOT)
        if not path.is_file() or path in private:
            continue
        if set(relative.parts) & SKIP_DIRS or any(p.endswith(".egg-info") for p in relative.parts):
            continue
        data = path.read_bytes()
        if b"\x00" not in data:
            yield path


def test_seed_patterns_are_meaningful() -> None:
    names, exacts = seed_terms()
    assert len(names) >= 15
    assert len(exacts) >= 10
    assert all(len(name.strip()) >= 3 for name in names)
    assert name_patterns("Example Air Cargo, Inc.") == {"example air cargo", "example air"}
    assert exact("ABC").search("an ABC call") and not exact("ABC").search("ABCD")
    assert exact("Example Air").search("Example\n Air Cargo")


def test_no_seed_name_or_identifier_in_public_files() -> None:
    names, exacts = seed_terms()
    findings = []
    for path in public_files():
        text = path.read_text(encoding="utf-8", errors="ignore")
        flat = normalize(text)
        relative = path.relative_to(ROOT).as_posix()
        findings += [f"{relative}: {n}" for n in sorted(names) if f" {n} " in flat]
        findings += [f"{relative}: {t}" for t, rule in sorted(exacts.items()) if rule.search(text)]
    assert not findings, "Seed-list names in public files:\n" + "\n".join(findings)
