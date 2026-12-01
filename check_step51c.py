"""Throwaway check for Step 5.1c. Fake holiday and Registrar clients: no network needed."""
import os
import secrets
import shutil
import sys
import tempfile

from clients.holidays_client import HolidaysConnectionError
from clients.registrar_client import (RegistrarAuthError, RegistrarBadResponse, RegistrarConfigError,
                                      RegistrarConnectionError, RegistrarUnavailable)
from hub import db, security
from hub.app import create_app, make_budgeted_sleep

if not os.environ.get("HUB_SECRET_KEY"):
    print("HUB_SECRET_KEY is missing from your .env")
    sys.exit(2)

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


class FakeHolidays:
    """Same shape as HolidaysClient.get_holidays(). 2026 'live', 2027 'fallback' with a warning."""

    def get_holidays(self, year, country="PH"):
        if year == 2030:
            raise HolidaysConnectionError("fake outage")
        if year == 2026:
            return {"country": country, "year": year, "source": "live", "warnings": [],
                    "holidays": {"2026-11-30": "Bonifacio Day",
                                 "2026-12-08": "Feast of the Immaculate Conception",
                                 "2026-12-25": "Christmas Day",
                                 "2026-12-30": "Rizal Day"}}
        return {"country": country, "year": year, "source": "fallback",
                "warnings": ["Test warning: fixed-date list only."],
                "holidays": {f"{year}-01-01": "New Year's Day"}}


class FakeRegistrar:
    def __init__(self, students=None, error=None):
        self.students, self.error, self.closed = students or [], error, False

    def fetch_all_students(self):
        if self.error is not None:
            raise self.error
        return list(self.students)

    def close(self):
        self.closed = True


state = {"next": None}


def factory():
    behavior = state["next"]
    if isinstance(behavior, Exception):
        raise behavior
    return behavior


def student_record(student_id, last_name, status):
    return {"student_id": student_id, "last_name": last_name, "first_name": "Test",
            "program_code": "IT", "year_level": 1, "status": status}


tmp = tempfile.mkdtemp(prefix="hub51c_")
try:
    db_file = os.path.join(tmp, "test.db")
    staff_pw, student_pw = secrets.token_urlsafe(14), secrets.token_urlsafe(14)
    conn = db.connect(db_file)
    db.init_db(conn)
    with conn:
        db.upsert_student(conn, student_record("2025-00001", "Alpha", "ENROLLED"))
        db.create_user(conn, "staff_test", security.hash_password(staff_pw), "staff")
        db.create_user(conn, "student_one", security.hash_password(student_pw), "student", "2025-00001")
    conn.close()

    app = create_app(db_file, holidays_client=FakeHolidays(), registrar_client_factory=factory)
    client = app.test_client()

    def login(username, password):
        r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
        return (r.get_json() or {}).get("token", "")

    staff, student = login("staff_test", staff_pw), login("student_one", student_pw)
    check("two logins worked", len(staff) > 20 and len(student) > 20)

    # ------------------------------------------------------------ deadline
    def deadline(query, token=None):
        return client.get("/api/v1/deadline?" + query, headers=bearer(token) if token else {})

    check("deadline without token -> 401", deadline("start=2026-11-27&days=1").status_code == 401)

    r = deadline("start=2026-11-27&days=1", student)
    body = r.get_json() or {}
    check("student: Fri 2026-11-27 + 1 working day = Tue 2026-12-01",
          r.status_code == 200 and body.get("deadline") == "2026-12-01")
    check("skipped list: Sat, Sun, then the Monday holiday",
          [s["date"] for s in body.get("skipped", [])] == ["2026-11-28", "2026-11-29", "2026-11-30"]
          and body["skipped"][0]["reason"] == "Saturday" and body["skipped"][2]["reason"] == "holiday: Bonifacio Day")
    check("data_sources and warnings are returned",
          body.get("data_sources") == ["live"] and body.get("warnings") == []
          and body.get("start") == "2026-11-27" and body.get("working_days") == 1)

    r = deadline("start=2026-11-27&days=5", staff)
    check("staff: + 5 working days = 2026-12-07", r.status_code == 200 and r.get_json().get("deadline") == "2026-12-07")
    r = deadline("start=2026-11-27&days=6", staff)
    check("+ 6 working days skips the 2026-12-08 holiday -> 2026-12-09",
          r.get_json().get("deadline") == "2026-12-09")
    r = deadline("start=2026-11-27&days=0", staff)
    body = r.get_json() or {}
    check("days=0 returns the start day, nothing skipped",
          body.get("deadline") == "2026-11-27" and body.get("skipped") == [] and body.get("data_sources") == [])
    r = deadline("start=2026-12-24&days=4", staff)
    body = r.get_json() or {}
    check("crossing New Year -> 2027-01-04", r.status_code == 200 and body.get("deadline") == "2027-01-04")
    check("both data sources and the warning are reported",
          body.get("data_sources") == ["fallback", "live"]
          and body.get("warnings") == ["Test warning: fixed-date list only."])

    bad_queries = [
        ("days=1", "MISSING_PARAM"),
        ("start=2026-11-27", "MISSING_PARAM"),
        ("start=2026-13-01&days=1", "BAD_PARAM"),
        ("start=27-11-2026&days=1", "BAD_PARAM"),
        ("start=2026-11-27%0A&days=1", "BAD_PARAM"),
        ("start=1999-12-31&days=1", "BAD_PARAM"),
        ("start=2099-01-01&days=1", "BAD_PARAM"),
        ("start=2026-11-27&days=abc", "BAD_PARAM"),
        ("start=2026-11-27&days=367", "BAD_PARAM"),
        ("start=2026-11-27&days=-1", "BAD_PARAM"),
        ("start=2026-11-27&days=1&days=2", "BAD_PARAM"),
        ("start=2026-11-27&start=2026-11-28&days=1", "BAD_PARAM"),
        ("start=2026-11-27&days=1&foo=1", "UNKNOWN_PARAM"),
    ]
    for query, expected in bad_queries:
        r = deadline(query, staff)
        check(f"?{query} -> 400 {expected}", r.status_code == 400 and code_of(r) == expected)
    r = deadline("start=2030-01-02&days=1", staff)
    check("holiday data outage -> 503 UPSTREAM_UNAVAILABLE", r.status_code == 503 and code_of(r) == "UPSTREAM_UNAVAILABLE")

    # ---------------------------------------------------------------- sync
    sync_url = "/api/v1/sync/registrar"
    c = db.connect(db_file)
    runs_before = db.count_rows(c, "import_runs")
    c.close()

    check("sync without token -> 401", client.post(sync_url).status_code == 401)
    check("student runs sync -> 403", client.post(sync_url, headers=bearer(student)).status_code == 403)
    r = client.get(sync_url, headers=bearer(staff))
    check("GET on sync -> 405", r.status_code == 405)
    r = client.post(sync_url, json={"x": 1}, headers=bearer(staff))
    check("sync with a body -> 400 UNEXPECTED_BODY", r.status_code == 400 and code_of(r) == "UNEXPECTED_BODY")

    lock = app.extensions["hub_sync_lock"]
    lock.acquire()
    try:
        r = client.post(sync_url, headers=bearer(staff))
    finally:
        lock.release()
    check("second sync while one is running -> 409 SYNC_IN_PROGRESS", r.status_code == 409 and code_of(r) == "SYNC_IN_PROGRESS")

    failing = [
        (RegistrarUnavailable("busy", status=503), 503, "UPSTREAM_UNAVAILABLE"),
        (RegistrarConnectionError("cannot connect"), 503, "UPSTREAM_UNAVAILABLE"),
        (RegistrarAuthError("key sk-TESTSECRET123 rejected", status=401), 502, "UPSTREAM_ERROR"),
        (RegistrarBadResponse("not json"), 502, "UPSTREAM_ERROR"),
    ]
    for error, status, code in failing:
        fake = FakeRegistrar(error=error)
        state["next"] = fake
        r = client.post(sync_url, headers=bearer(staff))
        check(f"{type(error).__name__} -> {status} {code}", r.status_code == status and code_of(r) == code)
        check(f"  ... client was closed and nothing leaked", fake.closed and "TESTSECRET123" not in r.get_data(as_text=True))
        if status == 503:
            check("  ... Retry-After header is present", r.headers.get("Retry-After") == "10")
    state["next"] = RegistrarConfigError("REGISTRAR_API_KEY is not set")
    r = client.post(sync_url, headers=bearer(staff))
    check("missing Registrar key -> 500 SYNC_NOT_CONFIGURED", r.status_code == 500 and code_of(r) == "SYNC_NOT_CONFIGURED")
    c = db.connect(db_file)
    check("failed syncs wrote no import run", db.count_rows(c, "import_runs") == runs_before)
    c.close()

    fake = FakeRegistrar(students=[
        student_record("2025-00010", "Gamma", "ENROLLED"),
        student_record("2025-00011", "Delta", "LOA"),
        {**student_record("2025-00099", "Bad", "ENROLLED"), "program_code": "XX"},
    ])
    state["next"] = fake
    r = client.post(sync_url, headers=bearer(staff))
    body = r.get_json() or {}
    check("good sync -> 200 with summary (3 total, 2 accepted, 1 rejected, 1 LOA)",
          r.status_code == 200 and body.get("total") == 3 and body.get("accepted") == 2
          and body.get("rejected") == 1 and body.get("loa") == 1 and isinstance(body.get("run_id"), int))
    check("Registrar client was closed", fake.closed)
    c = db.connect(db_file)
    rejects = [row["record_ref"] for row in c.execute("SELECT record_ref FROM reject_log")]
    students_total = db.count_rows(c, "students")
    runs_after = db.count_rows(c, "import_runs")
    c.close()
    check("rejected record is logged with a masked reference", rejects == ["2025-***99"])
    check("2 new students stored (3 in total), 1 new import run", students_total == 3 and runs_after == runs_before + 1)

    r = client.get("/api/v1/students/2025-00010/clearance", headers=bearer(staff))
    check("synced student has a clearance answer (PENDING: no accounting record)",
          r.status_code == 200 and r.get_json().get("overall") == "PENDING")
    r = client.get("/api/v1/students/2025-00011/clearance", headers=bearer(staff))
    check("synced LOA student -> NOT_APPLICABLE_LOA", r.get_json().get("overall") == "NOT_APPLICABLE_LOA")
    r = client.get("/api/v1/imports", headers=bearer(staff))
    check("the sync shows up in GET /imports as source 'registrar'",
          any(item["source"] == "registrar" for item in (r.get_json() or {}).get("imports", [])))

    # -------------------------------------------------- wait budget helper
    slept = []
    budgeted = make_budgeted_sleep(5, sleeper=slept.append)
    for seconds in (2, 2, 30, 2):
        budgeted(seconds)
    check("wait budget: 2 + 2 + 1 seconds, then no more waiting", slept == [2.0, 2.0, 1.0])
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print()
print("All checks passed." if failures == 0 else f"{failures} check(s) FAILED.")
sys.exit(1 if failures else 0)