"""Accounting CSV adapter (R9, R11): verified bytes in, common-schema records and rejects out.

Nothing here touches the database. Money is Decimal, never float. Empty LastPaymentDate is allowed.
"""
import csv
import io
import re

from hub import security
from importers.common import (FileRejected, ParseResult, format_money, norm_name, parse_iso_date,
                              parse_money, short, to_centavos)

SOURCE = "accounting"
EXPECTED_HEADER = ["StudentNo", "Name", "Term", "Assessed", "Paid", "Balance", "LastPaymentDate"]
TERM_RE = re.compile(r"(?:1S|2S|SS) [0-9]{4}-[0-9]{4}")


def _map_row(row, index, masterlist, accepted_ids, file_name):
    """Check one CSV row. Returns (ref, reasons, raw, record_or_None, warnings)."""
    ref = f"row {index}"
    if len(row) != len(EXPECTED_HEADER):
        return ref, [f"expected {len(EXPECTED_HEADER)} columns but found {len(row)}"], {"columns": row}, None, []

    raw = dict(zip(EXPECTED_HEADER, row))
    reasons, warnings = [], []

    student_no = raw["StudentNo"]
    student_no_ok = security.is_valid_student_id(student_no)
    if not student_no_ok:
        reasons.append("student number does not match NNNN-NNNNN")

    term = raw["Term"].strip()
    if TERM_RE.fullmatch(term) is None:
        reasons.append(f"term invalid '{short(raw['Term'])}'")

    amounts = {}
    for column in ("Assessed", "Paid"):
        try:
            value = parse_money(raw[column])
        except ValueError:
            reasons.append(f"{column} not numeric '{short(raw[column])}'")
            continue
        if value < 0:
            reasons.append(f"{column} is negative")
        else:
            amounts[column] = value

    balance = None
    try:
        balance = parse_money(raw["Balance"])       # a negative balance (overpayment) is allowed (Q3)
    except ValueError:
        reasons.append(f"Balance not numeric '{short(raw['Balance'])}'")

    last_date = None
    if raw["LastPaymentDate"] != "":                # empty is allowed: the student has not paid yet
        try:
            last_date = parse_iso_date(raw["LastPaymentDate"])
        except ValueError:
            reasons.append(f"invalid date '{short(raw['LastPaymentDate'])}'")

    known = masterlist.get(student_no)
    if known is None:
        reasons.append("student not in Registrar masterlist")
    else:
        if not raw["Name"].strip():
            reasons.append("name missing")
        elif norm_name(raw["Name"]) != norm_name(f"{known['last_name']}, {known['first_name']}"):
            reasons.append("name does not match Registrar")
    if student_no_ok and student_no in accepted_ids:
        reasons.append("duplicate student (first row kept)")

    if reasons:
        return ref, reasons, raw, None, warnings

    if balance < 0:
        warnings.append(f"negative balance {format_money(balance)} (overpayment) accepted")
    if amounts["Assessed"] - amounts["Paid"] != balance:
        warnings.append(f"Assessed - Paid = {format_money(amounts['Assessed'] - amounts['Paid'])} "
                        f"but Balance says {format_money(balance)}; the signed Balance is used")

    if balance > 0:
        reason = f"balance {format_money(balance)} ({term})"
    elif balance < 0:
        reason = f"overpaid by {format_money(-balance)} ({term})"
    else:
        reason = f"no balance ({term})"
    record = {
        "student_id": student_no,
        "office": "accounting",
        "status": "HOLD" if balance > 0 else "CLEARED",
        "unreturned_books": 0,
        "amount_centavos": to_centavos(balance),
        "last_date": last_date,
        "reason": reason,
        "source_file": file_name,
        "record_ref": ref,
    }
    return ref, reasons, raw, record, warnings


def parse_accounting(data, file_name, masterlist):
    """Parse VERIFIED bytes of the Accounting export. Raises FileRejected for file-level problems."""
    try:
        text = bytes(data).decode("utf-8-sig")      # tolerates a BOM; the hash already covered the raw bytes
    except UnicodeDecodeError:
        raise FileRejected("CSV_BAD_ENCODING", "CSV is not valid UTF-8 text")
    try:
        rows = list(csv.reader(io.StringIO(text, newline="")))
    except csv.Error:
        raise FileRejected("CSV_BAD", "CSV could not be read (malformed quotes or oversized field)")
    if not rows or rows[0] != EXPECTED_HEADER:
        raise FileRejected("CSV_BAD_HEADER", "unexpected header; expected: " + ",".join(EXPECTED_HEADER))

    data_rows = [r for r in rows[1:] if r]          # blank lines are skipped
    result = ParseResult(source=SOURCE, file_name=file_name, total=len(data_rows))
    accepted_ids = set()
    for index, row in enumerate(data_rows, start=1):
        ref, reasons, raw, record, warnings = _map_row(row, index, masterlist, accepted_ids, file_name)
        if reasons:
            result.add_rejected(ref, reasons, raw)
            continue
        accepted_ids.add(record["student_id"])
        result.accepted.append(record)
        for message in warnings:
            result.add_warning(ref, message)
    return result   