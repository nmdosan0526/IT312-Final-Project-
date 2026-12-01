"""Throwaway check for Step 5.1a. Uses Flask's test client and temporary databases.
Passwords are random every run and never written to a file."""
import os
import secrets
import shutil
import sys
import tempfile

from hub import db, security, seed
from hub.app import create_app, require_roles
from hub.ratelimit import FailureLimiter

if not os.environ.get("HUB_SECRET_KEY"):
    print("HUB_SECRET_KEY is missing from your .env")
    sys.exit(2)

LOGIN = "/api/v1/auth/login"
LOGOUT = "/api/v1/auth/logout"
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


STUDENT = {"student_id": "2025-00001", "last_name": "Test", "first_name": "Student",
           "program_code": "IT", "year_level": 2, "status": "ENROLLED"}

tmp = tempfile.mkdtemp(prefix="hub51a_")
try:
    db_file = os.path.join(tmp, "test.db")
    staff_pw = secrets.token_urlsafe(14)
    student_pw = secrets.token_urlsafe(14)
    conn = db.connect(db_file)
    db.init_db(conn)
    with conn:
        db.upsert_student(conn, STUDENT)
        db.create_user(conn, "staff_test", security.hash_password(staff_pw), "staff")
        db.create_user(conn, "student_test", security.hash_password(student_pw), "student", STUDENT["student_id"])
    conn.close()

    app = create_app(db_file)

    def staff_only_view():
        return {"ok": True}

    app.add_url_rule("/_test/staff-only", "staff_only_test", require_roles("staff")(staff_only_view))
    client = app.test_client()

    # --- health, headers, errors
    r = client.get("/api/v1/health")
    check("health 200 without a token", r.status_code == 200 and r.get_json().get("status") == "ok")
    check("no-store and nosniff headers", r.headers.get("Cache-Control") == "no-store"
          and r.headers.get("X-Content-Type-Options") == "nosniff")
    r = client.get("/api/v1/nope")
    check("unknown URL -> 404 JSON error", r.status_code == 404 and code_of(r) == "NOT_FOUND")
    r = client.get(LOGIN)
    check("GET on login -> 405 with Allow header", r.status_code == 405 and code_of(r) == "METHOD_NOT_ALLOWED"
          and "POST" in r.headers.get("Allow", ""))

    # --- body validation (R11)
    r = client.post(LOGIN, data="{not json", content_type="application/json")
    check("invalid JSON -> 400 BAD_JSON", r.status_code == 400 and code_of(r) == "BAD_JSON")
    r = client.post(LOGIN, data="x")
    check("no JSON content type -> 400 BAD_JSON", r.status_code == 400 and code_of(r) == "BAD_JSON")
    r = client.post(LOGIN, json=[1, 2])
    check("JSON array body -> 400 BAD_JSON", r.status_code == 400 and code_of(r) == "BAD_JSON")
    r = client.post(LOGIN, json={"username": "a", "password": "b", "admin": True})
    check("unknown field -> 400 UNKNOWN_FIELD", r.status_code == 400 and code_of(r) == "UNKNOWN_FIELD")
    r = client.post(LOGIN, json={})
    check("missing fields -> 400 MISSING_FIELD", r.status_code == 400 and code_of(r) == "MISSING_FIELD")
    r = client.post(LOGIN, json={"username": 123, "password": "x"})
    check("non-text username -> 400 BAD_FIELD", r.status_code == 400 and code_of(r) == "BAD_FIELD")
    r = client.post(LOGIN, data="x" * (20 * 1024), content_type="application/json")
    check("20 KB body -> 413 TOO_LARGE", r.status_code == 413 and code_of(r) == "TOO_LARGE")

    # --- login
    r1 = client.post(LOGIN, json={"username": "nobody_here", "password": "whatever-password"})
    r2 = client.post(LOGIN, json={"username": "staff_test", "password": "wrong-password-123"})
    check("unknown user and wrong password -> same 401 message",
          r1.status_code == 401 and r2.status_code == 401
          and r1.get_json()["error"]["message"] == r2.get_json()["error"]["message"])
    r = client.post(LOGIN, json={"username": "staff_test", "password": staff_pw})
    body = r.get_json() or {}
    staff_token = body.get("token", "")
    check("staff login -> 200 with token, Bearer, expiry, role",
          r.status_code == 200 and len(staff_token) >= 20 and body.get("token_type") == "Bearer"
          and "expires_at" in body and body.get("role") == "staff")
    r = client.post(LOGIN, json={"username": "student_test", "password": student_pw})
    student_token = (r.get_json() or {}).get("token", "")
    check("student login -> 200 role student", r.status_code == 200 and r.get_json().get("role") == "student")

    c = db.connect(db_file)
    stored = [row["token_hash"] for row in c.execute("SELECT token_hash FROM tokens")]
    c.close()
    check("raw token is not stored in the tokens table", len(stored) >= 2 and staff_token not in stored)

    # --- role decorator
    r = client.get("/_test/staff-only")
    check("no token -> 401 with WWW-Authenticate", r.status_code == 401 and code_of(r) == "UNAUTHORIZED"
          and r.headers.get("WWW-Authenticate") == "Bearer")
    r = client.get("/_test/staff-only", headers={"Authorization": "Basic abc"})
    check("malformed header -> 401", r.status_code == 401)
    r = client.get("/_test/staff-only", headers=bearer("x" * 40))
    check("made-up token -> 401", r.status_code == 401)
    r = client.get("/_test/staff-only", headers=bearer(student_token))
    check("student token on staff route -> 403 FORBIDDEN", r.status_code == 403 and code_of(r) == "FORBIDDEN")
    r = client.get("/_test/staff-only", headers=bearer(staff_token))
    check("staff token on staff route -> 200", r.status_code == 200)

    # --- logout
    r = client.post(LOGOUT)
    check("logout without token -> 401", r.status_code == 401)
    r = client.post(LOGOUT, headers=bearer(staff_token))
    check("logout with token -> 204 and empty body", r.status_code == 204 and r.data == b"")
    r = client.post(LOGOUT, headers=bearer(staff_token))
    check("token no longer works after logout -> 401", r.status_code == 401)

    # --- rate limiting with a fake clock (no real waiting)
    clock = [1000.0]
    user_lim = FailureLimiter(3, 300, clock=lambda: clock[0])
    ip_lim = FailureLimiter(100, 300, clock=lambda: clock[0])
    c2 = create_app(db_file, user_limiter=user_lim, ip_limiter=ip_lim).test_client()
    codes = [c2.post(LOGIN, json={"username": "Staff_Test", "password": "wrong-password-123"}).status_code
             for _ in range(3)]
    check("3 wrong passwords -> 401 each", codes == [401, 401, 401])
    r = c2.post(LOGIN, json={"username": "staff_test", "password": staff_pw})
    wait = r.headers.get("Retry-After", "")
    check("4th try (even correct, other letter case) -> 429 with Retry-After",
          r.status_code == 429 and code_of(r) == "TOO_MANY_ATTEMPTS" and wait.isdigit() and 1 <= int(wait) <= 300)
    r = c2.post(LOGIN, json={"username": "student_test", "password": student_pw})
    check("a different username is not blocked", r.status_code == 200)
    clock[0] += 301
    r = c2.post(LOGIN, json={"username": "staff_test", "password": staff_pw})
    check("after the window passes, login works again", r.status_code == 200)

    # --- seed --student
    seed_db = os.path.join(tmp, "seed.db")
    seed_pw = secrets.token_urlsafe(14)
    saved = {k: os.environ.get(k) for k in ("HUB_DB_PATH", "HUB_SEED_STUDENT_PASSWORD")}
    os.environ["HUB_DB_PATH"] = seed_db
    os.environ["HUB_SEED_STUDENT_PASSWORD"] = seed_pw
    try:
        c = db.connect(seed_db)
        db.init_db(c)
        c.close()
        rc_bad_id = seed.main(["--student", "2025-1"])
        rc_missing = seed.main(["--student", STUDENT["student_id"]])
        c = db.connect(seed_db)
        with c:
            db.upsert_student(c, STUDENT)
        c.close()
        rc_ok = seed.main(["--student", STUDENT["student_id"]])
        rc_dup = seed.main(["--student", STUDENT["student_id"]])
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    check("seed: malformed student ID refused", rc_bad_id == 1)
    check("seed: unknown student refused", rc_missing == 1)
    check("seed: existing student -> account created", rc_ok == 0)
    check("seed: second run refused (username exists)", rc_dup == 1)
    r = create_app(seed_db).test_client().post(LOGIN, json={"username": STUDENT["student_id"], "password": seed_pw})
    check("seeded student can log in with role student", r.status_code == 200 and r.get_json().get("role") == "student")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print()
print("All checks passed." if failures == 0 else f"{failures} check(s) FAILED.")
sys.exit(1 if failures else 0)