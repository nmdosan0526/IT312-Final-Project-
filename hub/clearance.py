"""Overall clearance rule (R7, R9). Computed at request time from stored data (D21).

Office results:
  registrar   CLEARED when the student record exists (the reason shows the enrolment status)
  library     imported row, or CLEARED "no library record" when the student has no row (D59)
  accounting  imported row, or PENDING "no accounting record received" when missing (D59)
  An active staff hold on an office forces that office to HOLD.

Overall result (D58, D75):
  student status LOA   -> NOT_APPLICABLE_LOA   (outstanding items are still listed)
  any office HOLD      -> HOLD
  any office PENDING   -> PENDING
  otherwise            -> CLEARED

Full student IDs are returned here. Masking (R16) is applied by the report/export layer.
"""
from hub import db

OVERALL_VALUES = ("CLEARED", "HOLD", "PENDING", "NOT_APPLICABLE_LOA")
OFFICE_ORDER = ("registrar", "library", "accounting")


def format_centavos(centavos):
    """4050 -> '40.50', -50000 -> '-500.00'. Integer maths only, so no float errors."""
    value = int(centavos)
    sign = "-" if value < 0 else ""
    value = abs(value)
    return f"{sign}{value // 100}.{value % 100:02d}"


def compute_overall(conn, student_id):
    """Return the clearance dict for one student, or None if the student is unknown."""
    student = db.get_student(conn, student_id)
    if student is None:
        return None
    rows = {r["office"]: r for r in db.list_clearance(conn, student_id)}
    manual = {}
    for hold in db.list_active_holds(conn, student_id):
        manual.setdefault(hold["office"], []).append(hold)

    offices, outstanding = {}, []

    reason = ("on leave of absence (LOA)" if student["status"] == "LOA"
              else f"enrolment status {student['status']}")
    offices["registrar"] = {"status": "CLEARED", "reason": reason, "last_date": None, "source_file": None}

    row = rows.get("library")
    if row is None:
        offices["library"] = {"status": "CLEARED", "reason": "no library record", "unreturned_books": 0,
                              "amount": "0.00", "last_date": None, "source_file": None}
    else:
        offices["library"] = {"status": row["status"], "reason": row["reason"],
                              "unreturned_books": row["unreturned_books"],
                              "amount": format_centavos(row["amount_centavos"]),
                              "last_date": row["last_date"], "source_file": row["source_file"]}

    row = rows.get("accounting")
    if row is None:
        offices["accounting"] = {"status": "PENDING", "reason": "no accounting record received",
                                 "amount": "0.00", "last_date": None, "source_file": None}
    else:
        offices["accounting"] = {"status": row["status"], "reason": row["reason"],
                                 "amount": format_centavos(row["amount_centavos"]),
                                 "last_date": row["last_date"], "source_file": row["source_file"]}

    for office in OFFICE_ORDER:
        entry = offices[office]
        if entry["status"] == "HOLD":
            item = {"office": office, "type": "imported", "detail": entry["reason"]}
            if "unreturned_books" in entry:
                item["unreturned_books"] = entry["unreturned_books"]
            if "amount" in entry:
                item["amount"] = entry["amount"]
            outstanding.append(item)
        elif entry["status"] == "PENDING":
            outstanding.append({"office": office, "type": "pending", "detail": entry["reason"]})
        for hold in manual.get(office, []):
            entry["status"] = "HOLD"
            outstanding.append({"office": office, "type": "manual_hold", "detail": hold["reason"],
                                "hold_id": hold["id"], "placed_at": hold["placed_at"]})

    if student["status"] == "LOA":
        overall = "NOT_APPLICABLE_LOA"
        why = "Student is on leave of absence; clearance is not applicable this term."
        if outstanding:
            why += " Outstanding items are shown for reference."
    else:
        holds = [o for o in OFFICE_ORDER if offices[o]["status"] == "HOLD"]
        pending = [o for o in OFFICE_ORDER if offices[o]["status"] == "PENDING"]
        if holds:
            overall, why = "HOLD", "On hold at: " + ", ".join(holds)
        elif pending:
            overall, why = "PENDING", "Waiting for a record from: " + ", ".join(pending)
        else:
            overall, why = "CLEARED", "All offices cleared."

    return {
        "student_id": student["student_id"],
        "name": f"{student['last_name']}, {student['first_name']}",
        "program_code": student["program_code"],
        "year_level": student["year_level"],
        "student_status": student["status"],
        "overall": overall,
        "reason": why,
        "offices": offices,
        "outstanding": outstanding,
    }


def compute_all(conn):
    """Clearance dicts for every student, ordered by student ID (used by exports in Step 5.2)."""
    return [compute_overall(conn, sid) for sid in db.list_student_ids(conn)]