"""Report builders for the export endpoints (R10, R16).

What lives here:
  * csv_safe / csv_cell : protection against spreadsheet formula injection
  * masked_raw          : mask student IDs inside a stored raw reject record
  * clearance_record    : one flat, MASKED row per student (no names, no emails)
  * reject_record       : one flat, MASKED row per reject_log entry
  * to_csv              : rows -> CSV text

NOTE (D118): csv_safe and masked_raw are also defined in automate_imports.py. They are
kept identical on purpose until a small cleanup makes that script import them from here.
"""
import csv
import io
import json
import re
from datetime import datetime, timezone

from hub import security

EXPORT_FORMATS = ("csv", "json")

CLEARANCE_COLUMNS = (
    "student_id", "program_code", "year_level", "student_status", "overall",
    "registrar_status", "library_status", "accounting_status",
    "unreturned_books", "library_amount", "accounting_amount", "outstanding_items",
)
REJECT_COLUMNS = ("import_run", "source", "file", "record_ref", "reasons", "raw_record_masked", "created_at")

# Money strings produced by clearance.format_centavos look like 40.50 or -500.00.
_MONEY_RE = re.compile(r"-?[0-9]+\.[0-9]{2}")
MAX_REASON_LENGTH = 300


def report_stamp():
    """UTC time for file names, e.g. 20261201T103000Z."""
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


# ------------------------------------------------------------ CSV safety

def csv_safe(text):
    """Stop spreadsheet formula injection: a leading = + - @ (or tab/CR) gets a ' in front."""
    text = str(text)
    if text and text[0] in "=+-@\t\r":
        return "'" + text
    return text


def csv_cell(value):
    """Turn one value into safe CSV cell text (D119).

    Whole numbers and strict money strings (-500.00) stay as they are, so spreadsheets still
    see numbers. Everything else is treated as text and protected with csv_safe.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return csv_safe(str(value))
    if isinstance(value, int):
        return str(value)
    if isinstance(value, (list, tuple)):
        return csv_safe(" | ".join(str(item) for item in value))
    text = str(value)
    if _MONEY_RE.fullmatch(text):
        return text
    return csv_safe(text)


def to_csv(columns, records):
    """Header row plus one row per record dict. Returns the CSV as text."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(columns)
    for record in records:
        writer.writerow([csv_cell(record[column]) for column in columns])
    return buffer.getvalue()


# --------------------------------------------------------------- masking

def masked_raw(raw_json):
    """Mask the student number field directly (handles malformed IDs), then any well-formed ID in the text."""
    try:
        data = json.loads(raw_json)
    except (TypeError, ValueError):
        return security.mask_ids_in_text(raw_json)
    if isinstance(data, dict):
        for key in ("studentNo", "StudentNo", "student_id"):
            if isinstance(data.get(key), str):
                data[key] = security.mask_student_id(data[key])
    return security.mask_ids_in_text(json.dumps(data, ensure_ascii=False))


# --------------------------------------------------------------- records

def clearance_record(result):
    """Flat export row from clearance.compute_overall(). The student ID is masked (R16, D116)."""
    offices = result["offices"]
    library, accounting = offices["library"], offices["accounting"]
    return {
        "student_id": security.mask_student_id(result["student_id"]),
        "program_code": result["program_code"],
        "year_level": result["year_level"],
        "student_status": result["student_status"],
        "overall": result["overall"],
        "registrar_status": offices["registrar"]["status"],
        "library_status": library["status"],
        "accounting_status": accounting["status"],
        "unreturned_books": library.get("unreturned_books", 0),
        "library_amount": library.get("amount", "0.00"),
        "accounting_amount": accounting.get("amount", "0.00"),
        "outstanding_items": len(result["outstanding"]),
    }


def reject_record(run, rej):
    """Flat export row for one reject_log entry. Every place an ID could hide is masked (R16)."""
    try:
        reasons = json.loads(rej["reasons"])
        if not isinstance(reasons, list):
            raise ValueError("reasons is not a list")
        reasons = [security.mask_ids_in_text(str(r))[:MAX_REASON_LENGTH] for r in reasons]
    except (TypeError, ValueError):
        reasons = ["(reasons could not be read)"]   # D122
    return {
        "import_run": run["id"],
        "source": rej["source"],
        "file": security.mask_ids_in_text(run["file_name"]),
        "record_ref": security.mask_ids_in_text(rej["record_ref"]),
        "reasons": reasons,
        "raw_record_masked": masked_raw(rej["raw_record"]),
        "created_at": rej["created_at"],
    }