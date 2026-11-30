"""Library XML adapter (R9, R11): verified bytes in, common-schema records and rejects out.

XXE protection: the XML is parsed with defusedxml, which refuses entity declarations and
external references (XXE, "billion laughs"). A file that uses them is rejected as a whole
before any record is read. Nothing here touches the database.
"""
import re
from decimal import Decimal

from defusedxml import ElementTree as SafeET
from defusedxml.common import DefusedXmlException

from hub import security
from importers.common import (FileRejected, ParseResult, format_money, parse_money, parse_us_date,
                              short, to_centavos)

SOURCE = "library"
PROGRAM_MAP = {"BSA": "AGRI", "BSED-MATH": "EDMATH", "BSCRIM": "CRIM", "BSIS": "IS", "BSIT": "IT"}
EXPECTED_FIELDS = ("name", "studentNo", "program", "yearLevel", "email",
                   "lastBorrowed", "unreturnedBooks", "unpaidFines")

CARD_RE = re.compile(r"LIB-[0-9]{4}")
# LAST, First M.   (UPPERCASE surname, comma, space, given name(s), optional initial with a dot)
NAME_RE = re.compile(r"[A-Z][A-Z'\- ]*, [A-Z][A-Za-z'\-]*(?: [A-Z][A-Za-z'\-]*)*(?: [A-Z]\.)?")
YEAR_RE = re.compile(r"[1-6]")
COUNT_RE = re.compile(r"[0-9]{1,4}")


def _map_borrower(el, index, masterlist, accepted_ids, file_name):
    """Check one <borrower>. Returns (ref, reasons, raw, record_or_None, warnings)."""
    card = el.get("card")
    card_ok = isinstance(card, str) and CARD_RE.fullmatch(card) is not None
    ref = card if card_ok else f"record {index}"
    raw = {"card": card}
    for child in el:
        raw[str(child.tag)] = (child.text or "").strip()
    reasons, warnings = [], []
    if not card_ok:
        reasons.append("card missing or malformed")

    tags = [str(child.tag) for child in el]
    if sorted(tags) != sorted(EXPECTED_FIELDS):
        parts = []
        missing = [t for t in EXPECTED_FIELDS if t not in tags]
        extra = sorted(set(tags) - set(EXPECTED_FIELDS))
        if missing:
            parts.append("missing " + ", ".join(missing))
        if extra:
            parts.append("unexpected " + ", ".join(short(t) for t in extra))
        if len(tags) != len(set(tags)):
            parts.append("a field is repeated")
        reasons.append("missing or unexpected field(s): " + "; ".join(parts))
        return ref, reasons, raw, None, warnings

    if NAME_RE.fullmatch(raw["name"]) is None:
        reasons.append("name not in 'LAST, First M.' format")

    student_no = raw["studentNo"]
    student_no_ok = security.is_valid_student_id(student_no)
    if not student_no_ok:
        reasons.append("student number does not match NNNN-NNNNN")

    program = PROGRAM_MAP.get(raw["program"])
    if program is None:
        reasons.append(f"unknown program code '{short(raw['program'])}'")

    if YEAR_RE.fullmatch(raw["yearLevel"]) is None:
        reasons.append("year level invalid")

    last_date = None
    try:
        last_date = parse_us_date(raw["lastBorrowed"])
    except ValueError:
        reasons.append(f"invalid date '{short(raw['lastBorrowed'])}'")

    books = None
    if COUNT_RE.fullmatch(raw["unreturnedBooks"]) is None:
        reasons.append("unreturned books invalid")
    else:
        books = int(raw["unreturnedBooks"])

    fines = None
    try:
        fines = parse_money(raw["unpaidFines"])
        if fines < 0:
            reasons.append(f"negative fine {short(raw['unpaidFines'])}")
    except ValueError:
        reasons.append(f"fine not a valid amount '{short(raw['unpaidFines'])}'")

    if student_no not in masterlist:       # runs even when the format is bad (D54)
        reasons.append("student not in Registrar masterlist")
    if student_no_ok and student_no in accepted_ids:
        reasons.append("duplicate student (first record kept)")

    if reasons:
        return ref, reasons, raw, None, warnings

    known = masterlist[student_no]
    if known["program_code"] != program:
        warnings.append(f"program differs from Registrar (library {program}, Registrar {known['program_code']})")
    if known["year_level"] != int(raw["yearLevel"]):
        warnings.append(f"year level differs from Registrar (library {raw['yearLevel']}, "
                        f"Registrar {known['year_level']})")

    parts = []
    if books > 0:
        parts.append(f"{books} unreturned book(s)")
    if fines > 0:
        parts.append(f"unpaid fines {format_money(fines)}")
    record = {
        "student_id": student_no,
        "office": "library",
        "status": "HOLD" if (books > 0 or fines > Decimal("0")) else "CLEARED",
        "unreturned_books": books,
        "amount_centavos": to_centavos(fines),
        "last_date": last_date,
        "reason": "; ".join(parts) if parts else "no outstanding items",
        "source_file": file_name,
        "record_ref": ref,
    }
    return ref, reasons, raw, record, warnings


def parse_library(data, file_name, masterlist):
    """Parse VERIFIED bytes of the Library export. Raises FileRejected for file-level problems."""
    try:
        root = SafeET.fromstring(bytes(data))
    except DefusedXmlException:
        raise FileRejected("XML_FORBIDDEN", "XML uses entities or external references, which are not allowed")
    except (SafeET.ParseError, ValueError):
        raise FileRejected("XML_BAD", "XML is not well-formed")

    if root.tag != "borrowers":
        raise FileRejected("XML_BAD_ROOT", "root element must be <borrowers>")
    borrowers = list(root)
    for child in borrowers:
        if child.tag != "borrower":
            raise FileRejected("XML_BAD_STRUCTURE", f"unexpected element <{short(child.tag)}> under <borrowers>")

    result = ParseResult(source=SOURCE, file_name=file_name, total=len(borrowers))
    accepted_ids = set()
    for index, el in enumerate(borrowers, start=1):
        ref, reasons, raw, record, warnings = _map_borrower(el, index, masterlist, accepted_ids, file_name)
        if reasons:
            result.add_rejected(ref, reasons, raw)
            continue
        accepted_ids.add(record["student_id"])
        result.accepted.append(record)
        for message in warnings:
            result.add_warning(ref, message)
    return result