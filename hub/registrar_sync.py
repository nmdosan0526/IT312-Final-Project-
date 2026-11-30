"""Load the Registrar masterlist into the Hub database (R5, R9, R11).

Usage (project root, venv active, mock Registrar running):
    python -m hub.registrar_sync

Students that disappear from the Registrar API are NOT deleted (decision D42);
Step 4.1 only needs "is this student in the masterlist".
"""
import sys

from clients.registrar_client import RegistrarClient, RegistrarError
from hub import db, security

SYNC_SOURCE = "registrar"
SYNC_FILE_NAME = "registrar-api"


def validate_student_record(s):
    """Return a list of ALL problems with one Registrar record (empty list means OK)."""
    if not isinstance(s, dict):
        return ["record is not an object"]
    problems = []
    if not security.is_valid_student_id(s.get("student_id")):
        problems.append("invalid student_id format")
    for field in ("last_name", "first_name"):
        value = s.get(field)
        if not isinstance(value, str) or not value.strip():
            problems.append(f"{field} is missing or empty")
    if s.get("program_code") not in db.PROGRAMS:
        problems.append(f"unknown program_code {s.get('program_code')!r}")
    if s.get("status") not in db.STUDENT_STATUSES:
        problems.append(f"unknown status {s.get('status')!r}")
    year = s.get("year_level")
    if isinstance(year, bool) or not isinstance(year, int) or not 1 <= year <= 6:
        problems.append("year_level must be a whole number from 1 to 6")
    for field in ("middle_initial", "program_name", "email"):
        if s.get(field) is not None and not isinstance(s.get(field), str):
            problems.append(f"{field} must be text or null")
    return problems


def _clean(s):
    """Copy only the allowed fields, with text trimmed."""
    def text(value):
        return value.strip() if isinstance(value, str) else None
    return {
        "student_id": s["student_id"],
        "last_name": text(s["last_name"]),
        "first_name": text(s["first_name"]),
        "middle_initial": text(s.get("middle_initial")),
        "program_code": s["program_code"],
        "program_name": text(s.get("program_name")),
        "year_level": s["year_level"],
        "email": text(s.get("email")),
        "status": s["status"],
    }


def sync_students(conn, students):
    """Validate and upsert students in ONE transaction. Returns a summary dict."""
    accepted, rejected, loa = 0, 0, 0
    with conn:
        run_id = db.start_import_run(conn, SYNC_SOURCE, SYNC_FILE_NAME)
        for s in students:
            problems = validate_student_record(s)
            if problems:
                ref = security.mask_student_id(s.get("student_id")) if isinstance(s, dict) else "?"
                db.add_reject(conn, run_id, SYNC_SOURCE, ref, problems, s)
                rejected += 1
                continue
            db.upsert_student(conn, _clean(s))
            accepted += 1
            if s["status"] == "LOA":
                loa += 1
        db.finish_import_run(conn, run_id, "SUCCESS", len(students), accepted, rejected)
    return {"total": len(students), "accepted": accepted, "rejected": rejected, "loa": loa, "run_id": run_id}


def main():
    try:
        with RegistrarClient() as client:
            students = client.fetch_all_students()
    except RegistrarError as exc:
        print(f"Registrar sync failed [{exc.code}]: {exc.message}")
        return 1
    conn = db.connect()
    db.init_db(conn)
    result = sync_students(conn, students)
    print(f"Fetched {result['total']} students from the Registrar.")
    print(f"Accepted {result['accepted']}, rejected {result['rejected']}, on leave (LOA): {result['loa']}.")
    conn.close()
    return 0 if result["rejected"] == 0 else 2


if __name__ == "__main__":
    sys.exit(main())