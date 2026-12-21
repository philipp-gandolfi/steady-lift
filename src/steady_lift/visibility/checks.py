"""Identifier, location and clock checks for freight milestones.

Primary sources: ISO 6346 and the BIC check digit description for container numbers, the IATA
air waybill rule (modulus 7 of the serial), UNECE Recommendation 16 for UN/LOCODE, the Defense
Transportation Regulation Part II, Appendix L, and DLMS change ADC 303 for the TCN, and RFC 3339
for timestamps. See docs/visibility-mapping.md for the links.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from functools import lru_cache

CONTAINER_BODY = re.compile(r"[A-Z]{3}[UJZ][0-9]{6}")
LOCODE = re.compile(r"[A-Z]{2}[A-Z2-9]{3}")
AWB = re.compile(r"[0-9]{3}-?[0-9]{8}")
TCN = re.compile(r"[A-Z0-9]{17}")
BL = re.compile(r"[A-Z0-9][A-Z0-9-]{0,34}")
TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


def container_digit(body: str) -> int:
    """ISO 6346 check digit of the ten-character owner code, category and serial."""
    if CONTAINER_BODY.fullmatch(body) is None:
        raise ValueError("not an ISO 6346 owner code, category and serial number")
    total = 0
    for position, char in enumerate(body):
        if char.isdigit():
            value = int(char)
        else:
            # Letters count from A = 10 and skip the multiples of 11 (11, 22, 33).
            value = ord(char) - ord("A") + 10
            value += (value - 1) // 10
        total += value * 2**position
    return total % 11 % 10


@lru_cache(maxsize=65536)
def container_id(value: str) -> str | None:
    """Canonical container number if its check digit agrees, else None."""
    if not value.isascii():
        return None
    token = value.replace(" ", "").replace("-", "").upper()
    if len(token) != 11 or not token[-1].isdigit():
        return None
    body = token[:-1]
    if CONTAINER_BODY.fullmatch(body) and container_digit(body) == int(token[-1]):
        return token
    return None


@lru_cache(maxsize=65536)
def air_waybill_id(value: str) -> str | None:
    """Canonical air waybill number (prefix-serial) if the modulus-7 digit agrees, else None."""
    token = value.strip()
    if AWB.fullmatch(token) is None:
        return None
    digits = token.replace("-", "")
    if int(digits[3:10]) % 7 != int(digits[10]):
        return None
    return f"{digits[:3]}-{digits[3:]}"


@lru_cache(maxsize=65536)
def tcn_id(value: str) -> str | None:
    """Transportation Control Number: 17 letters or digits, no I or O in position 16."""
    token = value.strip().upper()
    if not token.isascii() or TCN.fullmatch(token) is None or token[15] in "IO":
        return None
    return token


@lru_cache(maxsize=65536)
def bill_of_lading_id(value: str) -> str | None:
    """Bill of lading reference: up to 35 letters, digits or hyphens. Carriers set the rest."""
    token = value.strip().upper()
    if not token.isascii() or BL.fullmatch(token) is None:
        return None
    return token


@lru_cache(maxsize=4096)
def location_id(value: str) -> str | None:
    """Canonical five-character UN/LOCODE from the combined or split ("US SAV") form."""
    if not value.isascii():
        return None
    token = value.strip().upper()
    if len(token) == 6 and token[2] == " ":
        token = token[:2] + token[3:]
    return token if LOCODE.fullmatch(token) else None


def utc_time(value: str) -> datetime:
    """Parse an RFC 3339 timestamp with a known offset and convert it to UTC."""
    text = value.strip()
    if TIMESTAMP.fullmatch(text) is None or text.endswith("-00:00"):
        raise ValueError("timestamp needs a date, a time and a known UTC offset")
    return datetime.fromisoformat(text).astimezone(UTC)


def utc_text(value: datetime) -> str:
    """Stable ISO 8601 UTC text with a trailing Z."""
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
