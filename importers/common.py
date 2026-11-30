"""Shared helpers for the importers (R9, R11).

Everything here is a pure function or a plain container. Nothing writes to the database.
"""
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

MAX_ECHO = 40  # how many characters of a bad value we copy into a reject reason


class FileRejected(Exception):
    """The WHOLE file is unusable (bad XML, wrong CSV header...). `code` is a short label for the log."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class ParseResult:
    source: str
    file_name: str
    total: int = 0
    accepted: list = field(default_factory=list)   # common-schema dicts
    rejected: list = field(default_factory=list)   # {"record_ref", "reasons", "raw_record"}
    warnings: list = field(default_factory=list)   # {"record_ref", "message"}

    def add_rejected(self, ref, reasons, raw):
        self.rejected.append({"record_ref": ref, "reasons": list(reasons), "raw_record": raw})

    def add_warning(self, ref, message):
        self.warnings.append({"record_ref": ref, "message": message})

    def summary(self):
        return (f"{self.source}: {self.total} records, {len(self.accepted)} accepted, "
                f"{len(self.rejected)} rejected, {len(self.warnings)} warnings")


def short(value):
    """A safe, short copy of a bad value for a reject reason (no control characters, max 40 chars)."""
    text = "" if value is None else str(value)
    text = "".join(ch if ch.isprintable() else "?" for ch in text)
    return text[:MAX_ECHO] + ("..." if len(text) > MAX_ECHO else "")


# ------------------------------------------------------------------ money

# Digits with optional real thousands groups, optional sign, at most 2 decimals.
_MONEY_RE = re.compile(r"-?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]{1,2})?")


def parse_money(text):
    """'1,500.00' -> Decimal('1500.00'). Raises ValueError for anything else (NaN, 1e3, abc, 1.234...)."""
    if not isinstance(text, str) or _MONEY_RE.fullmatch(text.strip()) is None:
        raise ValueError("not a valid amount")
    return Decimal(text.strip().replace(",", ""))


def to_centavos(amount):
    """Decimal pesos -> integer centavos, exactly. Raises ValueError if it would lose precision."""
    cents = amount * 100
    if cents != int(cents):
        raise ValueError("amount has more than 2 decimals")
    return int(cents)


def format_money(amount):
    return f"{amount:.2f}"


# ------------------------------------------------------------------ dates

_ISO_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_US_RE = re.compile(r"([0-9]{2})/([0-9]{2})/([0-9]{4})")


def parse_iso_date(text):
    """'2026-10-27' -> '2026-10-27'. Raises ValueError for impossible dates such as 2026-13-01."""
    if not isinstance(text, str) or _ISO_RE.fullmatch(text) is None:
        raise ValueError("date must look like YYYY-MM-DD")
    return date.fromisoformat(text).isoformat()


def parse_us_date(text):
    """'10/27/2026' (MM/DD/YYYY) -> '2026-10-27'. Raises ValueError for 31/09/2026, 02/30/2026, etc."""
    match = _US_RE.fullmatch(text) if isinstance(text, str) else None
    if match is None:
        raise ValueError("date must look like MM/DD/YYYY")
    month, day, year = (int(g) for g in match.groups())
    return date(year, month, day).isoformat()   # raises ValueError if the day does not exist


# ------------------------------------------------------------------ names

def norm_name(text):
    """Case-insensitive, whitespace-tolerant form used to compare names."""
    return " ".join(str(text).split()).casefold()


# -------------------------------------------------------------- masterlist

def load_masterlist(conn):
    """{student_id: {last_name, first_name, program_code, year_level, status}} from the Hub DB.
    The SQL has no user values, so there is nothing to parameterize."""
    rows = conn.execute(
        "SELECT student_id, last_name, first_name, program_code, year_level, status FROM students"
    ).fetchall()
    return {r["student_id"]: dict(r) for r in rows}