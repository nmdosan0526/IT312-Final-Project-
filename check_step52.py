"""Throwaway check for Step 5.2 (exports). Temporary database, Flask test client, random passwords."""
import csv
import io
import os
import re
import secrets
import shutil
import sys
import tempfile

from hub import db, reports, security
from hub.app import create_app

if not os.environ.get("HUB_SECRET_KEY"):
    print("HUB_SECRET_KEY is missing from your .env")
    sys.exit(2)

S1, S2, S3 = "2025-00001", "2025-00002", "2025-00003"
failures = 0


def check(name, condition):
    global failures
    print(("PASS  " if condition else "FAIL  ") + name)
    if not condition:
        failures += 1


def code_of(response):
    body = response.get_json(silent=True) or {}
    return (body.get("error") or {}).get("code")


def bearer(token):
    return {"Authorization": "Bearer " + token}


def student(student_id, last_name, program, year, status="ENROLLED"):
    return {"student_id": student_id, "last_name": last_name, "first_name": "Test", "program_code": program,
            "year_level": year, "status": status, "email": f"{last_name.lower()}@example.test"}


tmp = tempfile.mkdtemp(prefix="hub52_")
try:
    db_file = os.path.join(tmp, "test.db")
    staff_pw, student_pw = secrets.token_urlsafe(14), secrets.token_urlsafe(14)
    injection = '=HYPERLINK("http://example.test")'
    conn = db.connect(db_file)
    db.init_db(conn)
    with conn:
        db.upsert_student(conn, student(S1, "Alpha", "IT", 2))
        db.upsert_student(conn, student(S2, "Beta", "IT", 3))
        db.upsert_student(conn, student(S3, "Gamma", "CRIM", 2, "LOA"))
        db.upsert_clearance(conn, S1, "library", "CLEARED", reason="no unreturned items")
        db.upsert_clearance(conn, S1, "accounting", "CLEARED", reason="balance is zero")
        db.upsert_clearance(conn, S2, "library", "HOLD", unreturned_books=2, amount_centavos=4050,
                            reason="2 unreturned book(s); fines 40.50")
        db.upsert_clearance(conn, S2, "accounting", "CLEARED", reason="balance is zero")
        db.create_user(conn, "staff_test", security.hash_password(staff_pw), "staff")
        db.create_user(conn, "student_one", security.hash_password(student_pw), "student", S1)

        run1 = db.start_import_run(conn, "library", "library_export_2026-11-01.xml")
        db.finish_import_run(conn, run1, "SUCCESS", 5, 4, 1)
        db.add_reject(conn, run1, "library", "row 3", [injection],
                      {"studentNo": S1, "Name": "=evil"})
        run2 = db.start_import_run(conn, "library", "library_export_2026-11-02.xml")
        db.finish_import_run(conn, run2, "SUCCESS", 5, 3, 2)
        db.add_reject(conn, run2, "library", "row 9", [f"bad date for {S2}"],
                      {"studentNo": "2025-1234", "Name": "Someone"})
        conn.execute(
            "INSERT INTO reject_log (import_run_id, source, record_ref, reasons, raw_record, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)", (run2, "library", "row 10", "not json", "{}", db.now_iso()))
    conn.close()

    client = create_app(db_file).test_client()

    def login(username, password):
        r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
        return (r.get_json() or {}).get("token", "")

    staff, student_token = login("staff_test", staff_pw), login("student_one", student_pw)
    check("two logins worked", len(staff) > 20 and len(student_token) > 20)

    def get(path, token=None):
        return client.get("/api/v1/exports/" + path, headers=bearer(token) if token else {})

    # ------------------------------------------------ clearance export: access
    check("clearance export without token -> 401", get("clearance").status_code == 401)
    check("student asks for the clearance export -> 403", get("clearance", student_token).status_code == 403)

    # ---------------------------------------------------- clearance export: JSON
    r = get("clearance", staff)
    body = r.get_json() or {}
    text = r.get_data(as_text=True)
    rows = {row["student_id"]: row for row in body.get("rows", [])}
    check("staff default (JSON) -> 200, 3 rows, has generated_at and filters",
          r.status_code == 200 and body.get("count") == 3 and "generated_at" in body
          and body.get("filters") == {"overall": None, "program": None})
    check("all student IDs are masked", set(rows) == {"2025-***01", "2025-***02", "2025-***03"}
          and S1 not in text and S2 not in text and S3 not in text)
    check("no names and no emails in the export",
          all(word not in text for word in ("Alpha", "Beta", "Gamma", "example.test")))
    check("S1 is CLEARED", rows["2025-***01"]["overall"] == "CLEARED")
    row = rows["2025-***02"]
    check("S2 is HOLD with 2 books, 40.50 fines and 1 outstanding item",
          row["overall"] == "HOLD" and row["library_status"] == "HOLD" and row["unreturned_books"] == 2
          and row["library_amount"] == "40.50" and row["accounting_amount"] == "0.00"
          and row["outstanding_items"] == 1)
    check("S3 is NOT_APPLICABLE_LOA", rows["2025-***03"]["overall"] == "NOT_APPLICABLE_LOA")

    # -------------------------------------------------- clearance export: filters
    check("overall=HOLD -> 1 row", get("clearance?overall=HOLD", staff).get_json().get("count") == 1)
    check("program=IT -> 2 rows", get("clearance?program=IT", staff).get_json().get("count") == 2)
    r = get("clearance?program=CRIM", staff)
    check("program=CRIM -> the LOA student", r.get_json().get("count") == 1
          and r.get_json()["rows"][0]["overall"] == "NOT_APPLICABLE_LOA")
    check("overall=CLEARED&program=CRIM -> 0 rows", get("clearance?overall=CLEARED&program=CRIM", staff).get_json().get("count") == 0)
    for query, expected in [("format=xml", "BAD_PARAM"), ("format=CSV", "BAD_PARAM"),
                            ("format=csv&format=json", "BAD_PARAM"), ("overall=bogus", "BAD_PARAM"),
                            ("overall=hold", "BAD_PARAM"), ("program=XX", "BAD_PARAM"),
                            ("foo=1", "UNKNOWN_PARAM")]:
        r = get("clearance?" + query, staff)
        check(f"clearance?{query} -> 400 {expected}", r.status_code == 400 and code_of(r) == expected)

    # ----------------------------------------------------- clearance export: CSV
    r = get("clearance?format=csv", staff)
    table = list(csv.reader(io.StringIO(r.get_data(as_text=True))))
    check("CSV: 200, text/csv, UTF-8", r.status_code == 200 and r.headers.get("Content-Type", "").startswith("text/csv")
          and "utf-8" in r.headers.get("Content-Type", "").lower())
    check("CSV: attachment with a fixed, safe file name",
          re.fullmatch(r'attachment; filename="clearance_[0-9]{8}T[0-9]{6}Z\.csv"',
                       r.headers.get("Content-Disposition", "")) is not None)
    check("CSV: header row and 3 data rows", table[0] == list(reports.CLEARANCE_COLUMNS) and len(table) == 4)
    by_id = {line[0]: line for line in table[1:]}
    check("CSV: masked IDs only", set(by_id) == {"2025-***01", "2025-***02", "2025-***03"}
          and S2 not in r.get_data(as_text=True))
    check("CSV: S2 row has 2 books and 40.50", by_id["2025-***02"][8] == "2" and by_id["2025-***02"][9] == "40.50")

    # ------------------------------------------------------------ rejects export
    check("rejects export without token -> 401", get("rejects").status_code == 401)
    check("student asks for the rejects export -> 403", get("rejects", student_token).status_code == 403)
    r = get("rejects", staff)
    body = r.get_json() or {}
    text = r.get_data(as_text=True)
    check("rejects JSON: 200, 3 rows, newest run first",
          r.status_code == 200 and body.get("count") == 3 and body["rows"][0]["import_run"] == run2
          and body["rows"][-1]["import_run"] == run1 and body.get("runs_considered") == 20)
    check("rejects JSON: IDs masked in reasons and raw records",
          S1 not in text and S2 not in text and "2025-1234" not in text and "2025-***02" in text and "2025-***01" in text)
    check("rejects JSON: reasons are lists, unreadable reasons handled",
          all(isinstance(x["reasons"], list) for x in body["rows"])
          and any(x["reasons"] == ["(reasons could not be read)"] for x in body["rows"]))
    r = get("rejects?runs=1", staff)
    check("runs=1 -> only the newest run (2 rows)", r.get_json().get("count") == 2
          and all(x["import_run"] == run2 for x in r.get_json()["rows"]))
    r = get("rejects?format=csv", staff)
    table = list(csv.reader(io.StringIO(r.get_data(as_text=True))))
    injected = [line for line in table[1:] if line[3] == "row 3"]
    check("rejects CSV: header and 3 rows", table[0] == list(reports.REJECT_COLUMNS) and len(table) == 4)
    check("rejects CSV: a reason starting with = gets a leading apostrophe",
          len(injected) == 1 and injected[0][4].startswith("'="))
    check("rejects CSV: attachment file name", re.fullmatch(
        r'attachment; filename="rejects_[0-9]{8}T[0-9]{6}Z\.csv"', r.headers.get("Content-Disposition", "")) is not None)
    for query, expected in [("runs=0", "BAD_PARAM"), ("runs=101", "BAD_PARAM"), ("runs=abc", "BAD_PARAM"),
                            ("format=xml", "BAD_PARAM"), ("limit=5", "UNKNOWN_PARAM")]:
        r = get("rejects?" + query, staff)
        check(f"rejects?{query} -> 400 {expected}", r.status_code == 400 and code_of(r) == expected)

    # ------------------------------------------------------ reports.py unit checks
    check("csv_safe protects = + - @ tab", all(reports.csv_safe(x + "1") == "'" + x + "1" for x in ("=", "+", "-", "@", "\t")))
    check("csv_safe leaves normal text alone", reports.csv_safe("hello") == "hello" and reports.csv_safe("") == "")
    check("csv_cell keeps numbers and money, protects the rest",
          reports.csv_cell(5) == "5" and reports.csv_cell("-500.00") == "-500.00" and reports.csv_cell("40.50") == "40.50"
          and reports.csv_cell("-1+2") == "'-1+2" and reports.csv_cell("@SUM(A1)") == "'@SUM(A1)"
          and reports.csv_cell(None) == "" and reports.csv_cell(["=a", "b"]) == "'=a | b")
    check("masked_raw masks the studentNo field and IDs in plain text",
          "2025-***01" in reports.masked_raw('{"studentNo": "2025-00001", "x": "a"}')
          and reports.masked_raw("not json 2025-00001") == "not json 2025-***01")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print()
print("All checks passed." if failures == 0 else f"{failures} check(s) FAILED.")
sys.exit(1 if failures else 0)