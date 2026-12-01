"""Throwaway check for Step 5.1b. Temporary database, Flask test client, random passwords."""
import os
import secrets
import shutil
import sys
import tempfile

from hub import db, security
from hub.app import create_app

if not os.environ.get("HUB_SECRET_KEY"):
    print("HUB_SECRET_KEY is missing from your .env")
    sys.exit(2)

S1, S2, UNKNOWN = "2025-00001", "2025-00002", "2025-99999"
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


def student(student_id, last_name):
    return {"student_id": student_id, "last_name": last_name, "first_name": "Test",
            "program_code": "IT", "year_level": 2, "status": "ENROLLED"}


tmp = tempfile.mkdtemp(prefix="hub51b_")
try:
    db_file = os.path.join(tmp, "test.db")
    pw = {name: secrets.token_urlsafe(14) for name in ("staff", "s1", "s2")}
    conn = db.connect(db_file)
    db.init_db(conn)
    with conn:
        db.upsert_student(conn, student(S1, "Alpha"))
        db.upsert_student(conn, student(S2, "Beta"))
        db.upsert_clearance(conn, S1, "library", "CLEARED", reason="no unreturned items")
        db.upsert_clearance(conn, S1, "accounting", "CLEARED", reason="balance is zero")
        staff_uid = db.create_user(conn, "staff_test", security.hash_password(pw["staff"]), "staff")
        db.create_user(conn, "student_one", security.hash_password(pw["s1"]), "student", S1)
        db.create_user(conn, "student_two", security.hash_password(pw["s2"]), "student", S2)
        for source, name, status, message in [
            ("library", "library_export_2026-11-01.xml", "SUCCESS", None),
            ("accounting", "accounting_balances_2026-11-01.csv", "REJECTED_FILE", "HASH_MISMATCH: file was altered"),
            ("library", "library_export_2026-11-02.xml", "ERROR", "NO_MASTERLIST: check 2025-00001 first"),
        ]:
            run_id = db.start_import_run(conn, source, name)
            db.finish_import_run(conn, run_id, status, 10, 8, 2, message)
    conn.close()

    client = create_app(db_file).test_client()

    def login(username, password):
        r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
        return (r.get_json() or {}).get("token", "")

    staff = login("staff_test", pw["staff"])
    one = login("student_one", pw["s1"])
    two = login("student_two", pw["s2"])
    check("three logins worked", len(staff) > 20 and len(one) > 20 and len(two) > 20)

    def clearance_url(student_id):
        return f"/api/v1/students/{student_id}/clearance"

    # ---------------------------------------------------------- clearance
    r = client.get(clearance_url(S1))
    check("clearance without token -> 401", r.status_code == 401)
    r = client.get(clearance_url(S1), headers=bearer(one))
    body = r.get_json() or {}
    check("student reads own clearance -> 200 CLEARED",
          r.status_code == 200 and body.get("overall") == "CLEARED" and body.get("student_id") == S1
          and "offices" in body and "outstanding" in body)
    r = client.get(clearance_url(S2), headers=bearer(one))
    check("student reads another student -> 403", r.status_code == 403 and code_of(r) == "FORBIDDEN")
    r = client.get(clearance_url(UNKNOWN), headers=bearer(one))
    check("student asks for an unknown ID -> 403 (not 404, D87)", r.status_code == 403)
    r = client.get(clearance_url("abc"), headers=bearer(one))
    check("student asks for a malformed ID -> 403", r.status_code == 403)
    r = client.get(clearance_url(S2), headers=bearer(staff))
    check("staff reads any student -> 200 PENDING (no accounting record)",
          r.status_code == 200 and r.get_json().get("overall") == "PENDING")
    r = client.get(clearance_url(UNKNOWN), headers=bearer(staff))
    check("staff asks for unknown ID -> 404", r.status_code == 404 and code_of(r) == "STUDENT_NOT_FOUND")
    r = client.get(clearance_url("2025-1"), headers=bearer(staff))
    check("staff malformed ID -> 400", r.status_code == 400 and code_of(r) == "INVALID_STUDENT_ID")
    r = client.get(clearance_url(S1 + "%0A"), headers=bearer(staff))
    check("ID with trailing newline -> 400", r.status_code == 400)

    # -------------------------------------------------------------- holds
    holds_url = f"/api/v1/students/{S1}/holds"
    good = {"office": "library", "reason": "Unpaid lost-book fee"}
    r = client.post(holds_url, json=good)
    check("create hold without token -> 401", r.status_code == 401)
    r = client.post(holds_url, json=good, headers=bearer(one))
    check("student creates a hold -> 403", r.status_code == 403)
    r = client.post(holds_url, json=good, headers=bearer(staff))
    hold = r.get_json() or {}
    hold1 = hold.get("hold_id")
    check("staff creates hold -> 201 active", r.status_code == 201 and isinstance(hold1, int)
          and hold.get("active") is True and hold.get("office") == "library")
    r = client.get(clearance_url(S1), headers=bearer(one))
    body = r.get_json() or {}
    check("student now sees overall HOLD with a manual_hold item",
          body.get("overall") == "HOLD" and body["offices"]["library"]["status"] == "HOLD"
          and any(item.get("type") == "manual_hold" for item in body["outstanding"]))
    r = client.post(holds_url, json=good, headers=bearer(staff))
    check("same hold again -> 409 DUPLICATE_HOLD", r.status_code == 409 and code_of(r) == "DUPLICATE_HOLD")
    r = client.post(holds_url, json={"office": "cafeteria", "reason": "Unpaid lost-book fee"}, headers=bearer(staff))
    check("office not in allow-list -> 400", r.status_code == 400 and code_of(r) == "BAD_FIELD")
    r = client.post(holds_url, json={"office": "library", "reason": "line one\nline two"}, headers=bearer(staff))
    check("reason with a line break -> 400", r.status_code == 400 and code_of(r) == "BAD_FIELD")
    r = client.post(holds_url, json={"office": "library", "reason": "ab"}, headers=bearer(staff))
    check("reason too short -> 400", r.status_code == 400)
    r = client.post(holds_url, json={"office": "library", "reason": "x" * 201}, headers=bearer(staff))
    check("reason too long -> 400", r.status_code == 400)
    r = client.post(holds_url, json={"office": "library", "reason": 12345}, headers=bearer(staff))
    check("reason not text -> 400", r.status_code == 400)
    r = client.post(holds_url, json={"office": "library", "reason": "valid reason", "admin": True}, headers=bearer(staff))
    check("unknown field -> 400 UNKNOWN_FIELD", r.status_code == 400 and code_of(r) == "UNKNOWN_FIELD")
    r = client.post("/api/v1/students/2025-1/holds", json=good, headers=bearer(staff))
    check("hold for malformed student ID -> 400", r.status_code == 400)
    r = client.post(f"/api/v1/students/{UNKNOWN}/holds", json=good, headers=bearer(staff))
    check("hold for unknown student -> 404", r.status_code == 404 and code_of(r) == "STUDENT_NOT_FOUND")
    injection = "x'); DROP TABLE holds;--"
    r = client.post(holds_url, json={"office": "accounting", "reason": injection}, headers=bearer(staff))
    hold2 = (r.get_json() or {}).get("hold_id")
    c = db.connect(db_file)
    stored = c.execute("SELECT reason, placed_by FROM holds WHERE id = ?", (hold2,)).fetchone()
    holds_total = db.count_rows(c, "holds")
    c.close()
    check("SQL-injection text is stored as plain text and the table survives",
          r.status_code == 201 and stored is not None and stored["reason"] == injection and holds_total == 2)
    check("placed_by is the staff user's id (D98)", stored is not None and stored["placed_by"] == staff_uid)

    # ------------------------------------------------------------ release
    release = lambda hold_id, token=None: client.post(  # noqa: E731
        f"/api/v1/holds/{hold_id}/release", headers=bearer(token) if token else {})
    check("release without token -> 401", release(hold1).status_code == 401)
    check("student releases a hold -> 403", release(hold1, one).status_code == 403)
    r = release(hold1, staff)
    body = r.get_json() or {}
    check("staff releases hold -> 200, inactive, released_at set",
          r.status_code == 200 and body.get("active") is False and body.get("released_at"))
    r = release(hold1, staff)
    check("release again -> 409 ALREADY_RELEASED", r.status_code == 409 and code_of(r) == "ALREADY_RELEASED")
    r = release(99999, staff)
    check("unknown hold -> 404 HOLD_NOT_FOUND", r.status_code == 404 and code_of(r) == "HOLD_NOT_FOUND")
    r = release("abc", staff)
    check("hold id not a number -> 400", r.status_code == 400 and code_of(r) == "INVALID_HOLD_ID")
    r = release("99999999999", staff)
    check("huge hold id -> 400 (no crash)", r.status_code == 400)
    release(hold2, staff)
    r = client.get(clearance_url(S1), headers=bearer(one))
    check("after both releases the student is CLEARED again", (r.get_json() or {}).get("overall") == "CLEARED")

    # ------------------------------------------------------------ imports
    r = client.get("/api/v1/imports")
    check("imports without token -> 401", r.status_code == 401)
    r = client.get("/api/v1/imports", headers=bearer(one))
    check("student lists imports -> 403", r.status_code == 403)
    r = client.get("/api/v1/imports", headers=bearer(staff))
    body = r.get_json() or {}
    ids = [item["id"] for item in body.get("imports", [])]
    text = r.get_data(as_text=True)
    check("staff lists imports -> 200, 3 runs, newest first",
          r.status_code == 200 and body.get("count") == 3 and ids == sorted(ids, reverse=True))
    check("student ID inside a message is masked", "2025-***01" in text and S1 not in text)
    r = client.get("/api/v1/imports?limit=2", headers=bearer(staff))
    check("limit=2 -> 2 items", r.status_code == 200 and r.get_json().get("count") == 2)
    for query in ("limit=0", "limit=abc", "limit=101", "limit=1&limit=2", "limit=-1"):
        r = client.get("/api/v1/imports?" + query, headers=bearer(staff))
        check(f"?{query} -> 400 BAD_PARAM", r.status_code == 400 and code_of(r) == "BAD_PARAM")
    r = client.get("/api/v1/imports?foo=1", headers=bearer(staff))
    check("unknown query parameter -> 400 UNKNOWN_PARAM", r.status_code == 400 and code_of(r) == "UNKNOWN_PARAM")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print()
print("All checks passed." if failures == 0 else f"{failures} check(s) FAILED.")
sys.exit(1 if failures else 0)