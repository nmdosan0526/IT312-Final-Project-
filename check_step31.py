"""Throwaway sanity check for Step 3.1.

  python check_step31.py          Part A + C: fake session, no network, instant
  python check_step31.py --live   also Part B: talks to the mock Registrar on 127.0.0.1:8001
"""
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

os.environ.setdefault("HUB_SECRET_KEY", "test-only-secret-key")

import requests  # noqa: E402

from clients import registrar_client as rc  # noqa: E402
from hub import db, registrar_sync  # noqa: E402

KEY = "unit-test-key-xyz"


def check(label, condition):
    print(("PASS  " if condition else "FAIL  ") + label)
    if not condition:
        raise SystemExit(1)


class FakeResponse:
    def __init__(self, status=200, body=None, headers=None, bad_json=False):
        self.status_code = status
        self.headers = headers or {}
        self._body = body
        self._bad = bad_json

    def json(self):
        if self._bad:
            raise ValueError("not json")
        return self._body


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append({"url": url, "params": params, "headers": headers, "timeout": timeout})
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def make(responses, **kw):
    session = FakeSession(responses)
    sleeps = []
    client = rc.RegistrarClient(base_url="http://fake/api/v1", api_key=KEY, session=session,
                                sleep=sleeps.append, **kw)
    return client, session, sleeps


def stu(n):
    return {"student_id": f"2023-{n:05d}", "last_name": "Test", "first_name": "User",
            "middle_initial": "A", "program_code": "IT", "program_name": "BS IT",
            "year_level": 2, "email": "t@example.com", "status": "ENROLLED"}


def page(p, size, total, items, has_next):
    return FakeResponse(200, {"page": p, "size": size, "total": total, "has_next": has_next, "data": items})


def expect(label, exc_type, fn):
    try:
        fn()
    except exc_type as exc:
        check(f"{label} -> {exc_type.__name__}", KEY not in str(exc))
    else:
        check(f"{label} (expected {exc_type.__name__})", False)


# ------------------------------------------------------------------
print("=== Part A: client behaviour with a fake session ===")

client, session, sleeps = make([page(1, 2, 2, [stu(1), stu(2)], False)])
body = client.fetch_page(1, 2)
call = session.calls[0]
check("page 1 parsed", len(body["data"]) == 2)
check("X-API-Key header is sent", call["headers"]["X-API-Key"] == KEY)
check("timeout is set on the call", call["timeout"] == (rc.CONNECT_TIMEOUT, rc.READ_TIMEOUT))
check("paging parameters are sent", call["params"] == {"page": 1, "size": 2})

client, session, sleeps = make([FakeResponse(503, {"error": "busy"}, {"Retry-After": "2"}),
                                page(1, 2, 1, [stu(1)], False)])
client.fetch_page(1, 2)
check("503 then 200: succeeded after one retry", len(session.calls) == 2)
check("waited the Retry-After value (2.0 s)", sleeps == [2.0])

client, session, sleeps = make([FakeResponse(503, {}, {"Retry-After": "1"})] * 4)
expect("503 on every attempt", rc.RegistrarUnavailable, lambda: client.fetch_page(1, 2))
check("tried exactly 4 times, slept 3 times", len(session.calls) == 4 and len(sleeps) == 3)

for status, exc_type, name in ((401, rc.RegistrarAuthError, "401"),
                               (404, rc.RegistrarNotFound, "404"),
                               (400, rc.RegistrarBadRequest, "400"),
                               (500, rc.RegistrarServerError, "500 (other status)")):
    client, session, sleeps = make([FakeResponse(status, {"error": "nope"})])
    expect(f"HTTP {name}", exc_type, lambda: client.fetch_page(1, 2))
    check(f"HTTP {name} was NOT retried", len(session.calls) == 1 and sleeps == [])

client, session, sleeps = make([FakeResponse(503, {}, {"Retry-After": "1"}), FakeResponse(401, {"error": "bad key"})])
expect("503 first, then the real 401", rc.RegistrarAuthError, lambda: client.fetch_page(1, 2))
check("a 503 is retried before the 401 is seen", len(session.calls) == 2)

client, session, _ = make([FakeResponse(200, bad_json=True)])
expect("200 with bad JSON", rc.RegistrarBadResponse, lambda: client.fetch_page(1, 2))
client, session, _ = make([FakeResponse(200, ["not", "an", "object"])])
expect("JSON is a list, not an object", rc.RegistrarBadResponse, lambda: client.fetch_page(1, 2))
client, session, _ = make([FakeResponse(200, {"page": 1, "data": []})])
expect("page missing keys", rc.RegistrarBadResponse, lambda: client.fetch_page(1, 2))
client, session, _ = make([page(2, 2, 1, [stu(1)], False)])
expect("wrong page number echoed", rc.RegistrarBadResponse, lambda: client.fetch_page(1, 2))
client, session, _ = make([FakeResponse(200, {"page": 1, "size": 2, "total": 1, "has_next": "yes", "data": [stu(1)]})])
expect("has_next is not a boolean", rc.RegistrarBadResponse, lambda: client.fetch_page(1, 2))

client, session, _ = make([requests.exceptions.Timeout("slow")])
expect("timeout", rc.RegistrarConnectionError, lambda: client.fetch_page(1, 2))
check("timeout was not retried", len(session.calls) == 1)
client, session, _ = make([requests.exceptions.ConnectionError("refused")])
expect("connection refused", rc.RegistrarConnectionError, lambda: client.fetch_page(1, 2))

# Pagination
client, session, sleeps = make([
    page(1, 2, 3, [stu(1), stu(2)], True),
    FakeResponse(503, {}, {"Retry-After": "1"}),
    page(2, 2, 3, [stu(3)], False),
])
students = client.fetch_all_students(size=2)
check("pagination collects all 3 students across 2 pages", [s["student_id"] for s in students]
      == ["2023-00001", "2023-00002", "2023-00003"])
check("a 503 in the middle of paging was retried", len(session.calls) == 3 and sleeps == [1.0])

client, _, _ = make([page(1, 2, 5, [], True)])
expect("has_next true but empty page", rc.RegistrarBadResponse, lambda: client.fetch_all_students(size=2))
client, _, _ = make([page(1, 2, 5, [stu(1), stu(2)], False)])
expect("total does not match collected rows", rc.RegistrarBadResponse, lambda: client.fetch_all_students(size=2))
client, _, _ = make([page(1, 1, 2, [stu(1)], True), page(2, 1, 2, [stu(1)], False)])
expect("same student on two pages", rc.RegistrarBadResponse, lambda: client.fetch_all_students(size=1))

# get_student
client, session, _ = make([FakeResponse(200, stu(7))])
check("get_student returns the record", client.get_student("2023-00007")["student_id"] == "2023-00007")
check("get_student URL is built from the ID", session.calls[0]["url"] == "http://fake/api/v1/students/2023-00007")
client, session, _ = make([])
for bad in ("../../etc/passwd", "2023-1234", "2023-00007\n", "2023-00007/../x", None, 20230007):
    expect(f"get_student({bad!r}) refused locally", ValueError, lambda b=bad: client.get_student(b))
check("no HTTP call was made for bad IDs", session.calls == [])
client, _, _ = make([FakeResponse(200, stu(8))])
expect("server answers with a different student", rc.RegistrarBadResponse, lambda: client.get_student("2023-00007"))
client, _, _ = make([])
expect("page size 21 refused locally", ValueError, lambda: client.fetch_page(1, 21))
expect("page 0 refused locally", ValueError, lambda: client.fetch_page(0, 5))

# Retry-After parsing
check("Retry-After '3' -> 3.0", rc.parse_retry_after("3") == 3.0)
check("Retry-After '0' -> 0.0", rc.parse_retry_after("0") == 0.0)
check("Retry-After missing -> default 2.0", rc.parse_retry_after(None) == 2.0)
check("Retry-After garbage -> default", rc.parse_retry_after("abc") == 2.0)
check("Retry-After negative -> default", rc.parse_retry_after("-5") == 2.0)
check("Retry-After 'nan' -> default", rc.parse_retry_after("nan") == 2.0)
check("Retry-After 999 is capped at 30.0", rc.parse_retry_after("999") == 30.0)
future = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=10), usegmt=True)
check("Retry-After as an HTTP date works", 5.0 <= rc.parse_retry_after(future) <= 10.0)

# Config
os.environ.pop("REGISTRAR_API_KEY", None)
expect("missing API key", rc.RegistrarConfigError, lambda: rc.RegistrarClient(api_key=""))
expect("placeholder API key", rc.RegistrarConfigError, lambda: rc.RegistrarClient(api_key="change-me-registrar-key"))
expect("bad base URL", rc.RegistrarConfigError, lambda: rc.RegistrarClient(api_key=KEY, base_url="ftp://x"))

# ------------------------------------------------------------------
print("\n=== Part C: sync validation (in-memory database) ===")
conn = db.connect(":memory:")
db.init_db(conn)
loa = {**stu(10), "status": "LOA"}
records = [
    stu(1), loa,
    {**stu(2), "program_code": "BSHM"},
    {**stu(3), "student_id": "2026-1234"},
    {**stu(4), "year_level": True},
    {**stu(5), "last_name": ""},
    {**stu(6), "status": "DROPPED", "program_code": "XX"},
    "not a dict",
]
result = registrar_sync.sync_students(conn, records)
check("2 valid records accepted", result["accepted"] == 2 and db.count_rows(conn, "students") == 2)
check("6 invalid records rejected", result["rejected"] == 6 and db.count_rows(conn, "reject_log") == 6)
check("LOA student counted", result["loa"] == 1)
check("import run recorded", db.count_rows(conn, "import_runs") == 1)
rejects = db.list_rejects(conn, result["run_id"])
check("a record with two problems logs BOTH reasons", any(r["reasons"].count("unknown") == 2 for r in rejects))
check("reject_log ref is masked", all("2023-0" not in r["record_ref"] for r in rejects))
registrar_sync.sync_students(conn, [stu(1)])
check("syncing again does not duplicate students", db.count_rows(conn, "students") == 2)
conn.close()

# ------------------------------------------------------------------
if "--live" in sys.argv:
    from dotenv import load_dotenv; load_dotenv(override=True)
    print("\n=== Part B: live test against the mock Registrar (must be running on port 8001) ===")

    def noisy_sleep(seconds):
        print(f"      (503 received; waiting {seconds} s as Retry-After says)")
        waits.append(seconds)
        time.sleep(seconds)

    waits = []
    try:
        with rc.RegistrarClient(sleep=noisy_sleep) as live:
            check("health is ok", live.health())
            for n in range(1, 7):
                everyone = live.fetch_all_students()
                check(f"round {n}: fetched all {len(everyone)} students (40 expected)", len(everyone) == 40)
            check("at least one 503 was met and retried", len(waits) >= 1)
            check("get_student 2023-59928 is Morales", live.get_student("2023-59928")["last_name"] == "Morales")
            expect("unknown student 2099-00000", rc.RegistrarNotFound, lambda: live.get_student("2099-00000"))
        with rc.RegistrarClient(api_key="wrong-key", sleep=noisy_sleep) as bad:
            expect("wrong API key", rc.RegistrarAuthError, lambda: bad.get_student("2023-59928"))
    except rc.RegistrarConnectionError as exc:
        print("STOP: could not reach the mock:", exc.message)
        print("Start it in another terminal first (see the instructions), then run this again.")
        raise SystemExit(1)
else:
    print("\n(Skipped live test. Start the mock and run: python check_step31.py --live)")

print("\nALL CHECKS PASSED")
