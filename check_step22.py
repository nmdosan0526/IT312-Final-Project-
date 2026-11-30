"""Throwaway sanity check for Step 2.2. In-memory database only."""
import os
import time

os.environ.setdefault("HUB_SECRET_KEY", "test-only-secret-key")

from hub import db, security  # noqa: E402

FAST = 1000  # low iteration count so the checks run quickly


def check(label, condition):
    print(("PASS  " if condition else "FAIL  ") + label)
    if not condition:
        raise SystemExit(1)


# ---- password hashing
h1 = security.hash_password("correct horse battery", iterations=FAST)
h2 = security.hash_password("correct horse battery", iterations=FAST)
check("hash has expected format", h1.startswith("pbkdf2_sha256$1000$") and h1.count("$") == 3)
check("same password gives different hashes (random salt)", h1 != h2)
check("correct password verifies", security.verify_password("correct horse battery", h1))
check("wrong password fails", not security.verify_password("wrong password!!", h1))
check("malformed stored hash returns False, no crash", not security.verify_password("x", "garbage"))
check("wrong scheme returns False", not security.verify_password("x", "md5$1$aa$bb"))
check("None inputs return False", not security.verify_password(None, h1))

start = time.perf_counter()
security.hash_password("timing test password")
print(f"INFO  one hash at 600,000 iterations took {time.perf_counter() - start:.2f} s (this slowness is the point)")

# ---- users, login, tokens
conn = db.connect(":memory:")
db.init_db(conn)
with conn:
    db.upsert_student(conn, {
        "student_id": "2023-59928", "last_name": "Morales", "first_name": "Rhea",
        "middle_initial": "B", "program_code": "AGRI", "program_name": "BS Agriculture",
        "year_level": 4, "email": "r@example.com", "status": "ENROLLED"})
    db.upsert_student(conn, {
        "student_id": "2024-46072", "last_name": "Santos", "first_name": "Rhea",
        "middle_initial": "D", "program_code": "EDMATH", "program_name": "BS Ed Math",
        "year_level": 3, "email": "s@example.com", "status": "ENROLLED"})
    staff_id = db.create_user(conn, "staff1", security.hash_password("staff-password-1", FAST), "staff")
    student_user_id = db.create_user(conn, "rhea", security.hash_password("student-password-1", FAST),
                                     "student", "2023-59928")
    db.create_user(conn, "gone", security.hash_password("gone-password-1", FAST), "staff")
    conn.execute("UPDATE users SET active = 0 WHERE username = ?", ("gone",))

check("login with right password returns a token", security.login(conn, "staff1", "staff-password-1") is not None)
check("wrong password returns None", security.login(conn, "staff1", "nope-nope-nope") is None)
check("unknown user returns None", security.login(conn, "nobody", "whatever-123") is None)
check("inactive account cannot log in", security.login(conn, "gone", "gone-password-1") is None)
check("non-string credentials return None", security.login(conn, None, None) is None)

raw, expires = security.login(conn, "staff1", "staff-password-1")
stored = [r["token_hash"] for r in conn.execute("SELECT token_hash FROM tokens")]
check("raw token is NOT stored in the database", raw not in stored)
check("stored value is the keyed hash of the token", security.hash_token(raw) in stored)
check("valid token resolves to the user", security.authenticate_token(conn, raw)["username"] == "staff1")

flipped = raw[:-1] + ("A" if raw[-1] != "A" else "B")
check("tampered token is rejected", security.authenticate_token(conn, flipped) is None)
check("empty/short token is rejected", security.authenticate_token(conn, "abc") is None)

old_raw = "expired-token-0123456789-abcdef"
with conn:
    db.store_token(conn, security.hash_token(old_raw), staff_id, "2000-01-01T00:00:00+00:00")
check("expired token is rejected", security.authenticate_token(conn, old_raw) is None)

security.revoke_token(conn, raw)
check("revoked token is rejected", security.authenticate_token(conn, raw) is None)

# ---- Authorization header parsing and roles (401 vs 403)
staff_raw, _ = security.login(conn, "staff1", "staff-password-1")
student_raw, _ = security.login(conn, "rhea", "student-password-1")
check("parse_bearer accepts 'Bearer x'", security.parse_bearer("Bearer abc") == "abc")
check("parse_bearer rejects 'Basic x'", security.parse_bearer("Basic abc") is None)
check("parse_bearer rejects missing header", security.parse_bearer(None) is None)

user, err = security.authorize(conn, None, ("staff",))
check("no header -> 401", user is None and err[0] == 401)
user, err = security.authorize(conn, "Bearer not-a-real-token-at-all-123", ("staff",))
check("bad token -> 401", user is None and err[0] == 401)
user, err = security.authorize(conn, f"Bearer {student_raw}", ("staff",))
check("student on staff-only endpoint -> 403", user is None and err[0] == 403)
user, err = security.authorize(conn, f"Bearer {staff_raw}", ("staff",))
check("staff on staff-only endpoint -> allowed", err is None and user["role"] == "staff")
user, err = security.authorize(conn, f"Bearer {student_raw}", ("student", "staff"))
check("student on shared endpoint -> allowed", err is None and user["role"] == "student")
try:
    security.authorize(conn, f"Bearer {staff_raw}", ("admin",))
    check("unknown role in allow-list raises", False)
except ValueError:
    check("unknown role in allow-list raises", True)

student = db.get_user_by_id(conn, student_user_id)
staff = db.get_user_by_id(conn, staff_id)
check("student can see own record", security.can_access_student(student, "2023-59928"))
check("student cannot see another student", not security.can_access_student(student, "2024-46072"))
check("staff can see any student", security.can_access_student(staff, "2024-46072"))

# ---- validation
check("valid student ID accepted", security.is_valid_student_id("2023-59928"))
check("short ID rejected", not security.is_valid_student_id("2026-1234"))
check("trailing newline rejected", not security.is_valid_student_id("2023-59928\n"))
check("non-ASCII digits rejected", not security.is_valid_student_id("2023-\u0665\u0669\u0669\u0662\u0668"))
check("SQL text rejected as ID", not security.is_valid_student_id("2023-59928'; DROP TABLE students; --"))
check("good username accepted", security.validate_username("staff_1") == [])
check("username with space rejected", security.validate_username("bad name") != [])
check("short password rejected", security.validate_password("short") != [])

# ---- masking
check("mask normal ID", security.mask_student_id("2023-59928") == "2023-***28")
check("mask malformed ID", security.mask_student_id("2026-1234") == "*******34")
check("mask None", security.mask_student_id(None) == "")
check("mask IDs inside text",
      security.mask_ids_in_text("student 2023-59928 not in masterlist; dup of 2024-45481")
      == "student 2023-***28 not in masterlist; dup of 2024-***81")

print("\nALL CHECKS PASSED")
conn.close()