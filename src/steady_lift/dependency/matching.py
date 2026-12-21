"""Indexed legal-name matching and reviewed UEI-to-CIK overrides."""

import csv
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from steady_lift.core.provenance import Source
from steady_lift.dependency.api import is_https
from steady_lift.dependency.awards import Vendor, clean_uei
from steady_lift.dependency.config import Cutoff

LEGAL_SUFFIXES = (
    ("limited", "liability", "company"),
    ("l", "l", "c"),
    ("l", "l", "p"),
    ("p", "l", "c"),
    ("s", "a"),
    ("n", "v"),
    ("llc",),
    ("llp",),
    ("lp",),
    ("inc",),
    ("incorporated",),
    ("corp",),
    ("corporation",),
    ("co",),
    ("company",),
    ("ltd",),
    ("limited",),
    ("plc",),
    ("gmbh",),
    ("ag",),
    ("sa",),
    ("nv",),
)
MAX_POSTING_LENGTH = 200
CIK_PATTERN = re.compile(r"[0-9]{1,10}")


@dataclass(frozen=True)
class Issuer:
    """One legal title in the SEC ticker index."""

    name: str
    cik: str


@dataclass(frozen=True)
class Override:
    """Manual consolidation or private-company disposition for one UEI."""

    cik: str | None
    disposition: Literal["issuer", "private"]
    source: Source


class Match(BaseModel):
    """An auditable linkage attempt, including candidates that were withheld."""

    method: str
    score: float = Field(ge=0, le=1)
    cik: str | None = None
    candidate_cik: str | None = None
    candidate_name: str | None = None
    runner_up_cik: str | None = None
    runner_up_score: float | None = None
    explanation: str
    sources: list[Source]


def cik_of(value: Any) -> str:
    """Canonicalize a positive, one- to ten-digit SEC CIK."""
    value = str(value).strip()
    if not CIK_PATTERN.fullmatch(value) or int(value) == 0:
        raise ValueError("Invalid SEC CIK")
    return value.zfill(10)


def normalize(name: str) -> str:
    """Normalize punctuation, accents and trailing legal forms."""
    plain = "".join(
        char
        for char in unicodedata.normalize("NFKD", name.casefold())
        if not unicodedata.combining(char)
    ).replace("&", " and ")
    tokens = re.findall(r"[^\W_]+", plain)
    while tokens:
        suffix = next(
            (ending for ending in LEGAL_SUFFIXES if tuple(tokens[-len(ending) :]) == ending),
            (),
        )
        if not suffix or len(tokens) == len(suffix):
            break
        del tokens[-len(suffix) :]
    return " ".join(tokens)


def similar(left: str, right: str) -> float:
    """Compare normalized names on a 0–1 scale."""
    return round(SequenceMatcher(None, left, right, autojunk=False).ratio(), 6)


def _features(name: str) -> set[str]:
    padded = " " + name + " "
    return {"token:" + token for token in name.split()} | {
        "tri:" + padded[index : index + 3] for index in range(len(padded) - 2)
    }


def _review_stamp(value: str | None, uei: str, fallback: str, required: bool) -> str:
    """The day the reviewer made the decision, as a UTC timestamp."""
    text = (value or "").strip()
    if not text:
        if required:
            raise ValueError(f"Override for UEI {uei} needs a reviewed_on date (YYYY-MM-DD)")
        return fallback
    try:
        return f"{date.fromisoformat(text).isoformat()}T00:00:00Z"
    except ValueError as exc:
        raise ValueError(f"Override for UEI {uei} has an invalid reviewed_on date") from exc


def load_overrides(
    path: Path, retrieved_at: str, *, require_review_date: bool = False
) -> dict[str, Override]:
    """Load reviewed parent/recipient UEIs with a citation and a date for each decision."""
    mapping: dict[str, Override] = {}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            uei = clean_uei(row["uei"])
            disposition, url, note = (
                row[field].strip() for field in ("disposition", "source_url", "note")
            )
            cik = row["cik"].strip()
            if (
                not uei
                or uei in mapping
                or disposition not in {"issuer", "private"}
                or not is_https(url)
                or not note
                or (disposition == "issuer") != bool(cik)
            ):
                raise ValueError(
                    f"Invalid or duplicate entity override for UEI {uei or '(missing)'}"
                )
            source = Source(
                dataset="Reviewed dependency override",
                url=url,
                retrieved_at=_review_stamp(
                    row.get("reviewed_on"), uei, retrieved_at, require_review_date
                ),
                note=f"{path.name} UEI {uei}: {note}",
            )
            mapping[uei] = Override(cik_of(cik) if cik else None, disposition, source)
    return mapping


class Matcher:
    """Build a ticker index once, then score candidates for each grouped vendor."""

    def __init__(self, tickers: dict[str, Any], source: Source, cutoffs: dict[str, Cutoff]) -> None:
        self.source = source
        self.cutoffs = cutoffs
        self.issuers: list[tuple[Issuer, str]] = []
        self.exact: dict[str, set[int]] = defaultdict(set)
        self.postings: dict[str, set[int]] = defaultdict(set)
        seen = set()
        if not tickers:
            raise ValueError("SEC ticker index is empty")
        for row in tickers.values():
            issuer = Issuer(row["title"], cik_of(row["cik_str"]))
            name = normalize(issuer.name)
            key = (name, issuer.cik)
            if name and key not in seen:
                seen.add(key)
                index = len(self.issuers)
                self.issuers.append((issuer, name))
                self.exact[name].add(index)
                for feature in _features(name):
                    posting = self.postings[feature]
                    if len(posting) <= MAX_POSTING_LENGTH:
                        posting.add(index)

    def match(self, vendor: Vendor, overrides: dict[str, Override]) -> Match:
        """Use the reviewed mapping or compare plausible indexed issuer candidates."""
        override = overrides.get(vendor.key)
        if override:
            if override.disposition == "private":
                return Match(
                    method="manual_private",
                    score=0,
                    explanation="Reviewed override records private status.",
                    sources=[override.source],
                )
            return Match(
                method="manual_override",
                score=1,
                cik=override.cik,
                candidate_cik=override.cik,
                explanation="Reviewed override links this UEI to the issuer.",
                sources=[override.source],
            )
        if vendor.ambiguous_scope:
            return Match(
                method="unverified_group",
                score=0,
                explanation="Reported group identity requires independent confirmation.",
                sources=[self.source, *vendor.sources.values()],
            )
        name = normalize(vendor.name)
        indices = set(self.exact.get(name, ()))
        for feature in _features(name):
            posting = self.postings.get(feature, set())
            if len(posting) <= MAX_POSTING_LENGTH:
                indices.update(posting)

        scores: dict[str, tuple[float, Issuer]] = {}
        for index in sorted(indices):
            issuer, normalized = self.issuers[index]
            score = similar(name, normalized)
            current = scores.get(issuer.cik)
            if current is None or score > current[0]:
                scores[issuer.cik] = (score, issuer)
        ordered = sorted(scores.values(), key=lambda pair: (-pair[0], pair[1].cik))
        if not ordered:
            return Match(
                method="no_candidate",
                score=0,
                explanation="The ticker index yielded no candidate.",
                sources=[self.source],
            )

        score, best = ordered[0]
        runner_score, runner_cik = (
            (ordered[1][0], ordered[1][1].cik) if len(ordered) > 1 else (None, None)
        )
        if not self.cutoffs["weak_key_candidate"].contains(score):
            return Match(
                method="no_candidate",
                score=score,
                explanation="Indexed names yielded no plausible candidate.",
                sources=[self.source],
            )

        confident = self.cutoffs["minimum_score"].contains(score)
        separated = runner_score is None or self.cutoffs["minimum_margin"].contains(
            round(score - runner_score, 6)
        )
        if not confident:
            method, explanation = "weak_name", "Best name score is below the acceptance threshold."
        elif not separated:
            method, explanation = "ambiguous_name", "The top two issuer scores are too close."
        elif score == 1:
            method, explanation = "exact_name", "The normalized legal names match."
        else:
            method, explanation = (
                "fuzzy_name",
                "Close name match; a reviewer must confirm the issuer before its revenue is used.",
            )
        return Match(
            method=method,
            score=score,
            cik=best.cik if confident and separated and score == 1 else None,
            candidate_cik=best.cik,
            candidate_name=best.name,
            runner_up_cik=runner_cik,
            runner_up_score=runner_score,
            explanation=explanation,
            sources=[self.source],
        )
