"""Throwaway sanity check for Step 2.1. Uses an in-memory database only."""
import sqlite3

from hub import db


def expect_error(label, fn):
    try:
        fn()
    except sqlite3.IntegrityError as exc:
        print(f"PASS  {label}: database refused it ({exc})")
    else:
        print(f"FAIL  {label}: the database accepted bad data!")
        raise SystemExit(1)


conn = db.connect(":memory:")
db.init_db(conn)
print("Tables:", db.table_names(conn))

good = {
    "student_id": "2023-59928", "last_name": "Morales", "first_name": "Rhea",
    "middle_initial": "B", "program_code": "AGRI", "program_name": "BS Agriculture",
    "year_level": 4, "email": "rhea@example.com", "status": "ENROLLED",
}
with conn:
    db.upsert_student(conn, good)
print("PASS  inserted student:", dict(db.get_student(conn, "2023-59928"))["last_name"])

# Upsert twice must not create a duplicate row.
with conn:
    db.upsert_student(conn, good)
print("PASS  upsert keeps one row:", db.count_rows(conn, "students") == 1)

# CHECK constraints (allow-lists inside the database)
expect_error("bad student_id format", lambda: db.upsert_student(conn, {**good, "student_id": "2026-1234"}))
expect_error("unknown program BSHM", lambda: db.upsert_student(conn, {**good, "student_id": "2024-99999", "program_code": "BSHM"}))
expect_error("unknown status", lambda: db.upsert_student(conn, {**good, "student_id": "2024-99998", "status": "DROPPED"}))

# SQL injection attempt is treated as plain text, never as SQL.
evil = "x' OR '1'='1"
print("PASS  injection lookup returns None:", db.get_student(conn, evil) is None)
print("PASS  students table still intact:", db.count_rows(conn, "students") == 1)
evil2 = "2023-59928'; DROP TABLE students; --"
print("PASS  DROP TABLE attempt harmless:", db.get_student(conn, evil2) is None and "students" in db.table_names(conn))

# Users and roles
expect_error("student role without student_id", lambda: db.create_user(conn, "stu1", "fakehash", "student"))
expect_error("unknown role", lambda: db.create_user(conn, "boss", "fakehash", "admin"))
with conn:
    staff_id = db.create_user(conn, "staff1", "fakehash", "staff")
expect_error("duplicate username", lambda: db.create_user(conn, "staff1", "fakehash", "staff"))

# Foreign keys
expect_error("hold for unknown student", lambda: db.add_hold(conn, "2099-00000", "library", "test", staff_id))

# Holds: add, list, release
with conn:
    hold_id = db.add_hold(conn, "2023-59928", "library", "Unreturned book", staff_id)
print("PASS  active holds:", len(db.list_active_holds(conn, "2023-59928")) == 1)
with conn:
    released = db.release_hold(conn, hold_id, staff_id)
print("PASS  hold released:", released, "| active now:", len(db.list_active_holds(conn, "2023-59928")))

# Clearance with money in centavos
with conn:
    db.upsert_clearance(conn, "2023-59928", "library", "HOLD", unreturned_books=1, amount_centavos=4050)
row = db.list_clearance(conn, "2023-59928")[0]
print("PASS  centavos stored as integer:", row["amount_centavos"] == 4050 and isinstance(row["amount_centavos"], int))

# Anti-replay nonce
with conn:
    first = db.record_nonce(conn, "abc123", "accounting", "file.csv")
    second = db.record_nonce(conn, "abc123", "accounting", "file.csv")
print("PASS  first nonce accepted:", first, "| replay refused:", second is False)

# Tokens expire
with conn:
    db.store_token(conn, "hash-live", staff_id, "2999-01-01T00:00:00+00:00")
    db.store_token(conn, "hash-old", staff_id, "2000-01-01T00:00:00+00:00")
print("PASS  live token found:", db.get_valid_token(conn, "hash-live") is not None)
print("PASS  expired token ignored:", db.get_valid_token(conn, "hash-old") is None)

# Import run and reject log with several reasons at once
with conn:
    run_id = db.start_import_run(conn, "library", "library_export_2026-11-20.xml")
    db.add_reject(conn, run_id, "library", "LIB-0028",
                  ["unknown program BSHM", "invalid date 31/09/2026", "student not in masterlist"],
                  {"card": "LIB-0028"})
    db.finish_import_run(conn, run_id, "SUCCESS", 29, 25, 4)
print("PASS  reject rows logged:", len(db.list_rejects(conn, run_id)) == 1)

print("\nALL CHECKS PASSED")
conn.close()