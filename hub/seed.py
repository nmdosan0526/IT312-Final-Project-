"""Create staff or student accounts without putting a password in Git (R12, R13).

Usage (project root, venv active):
    python -m hub.seed --username staff1          # staff account
    python -m hub.seed --student 2025-12345       # student account for that student

The password is asked at a hidden prompt. For automation you may instead set
HUB_SEED_STAFF_PASSWORD (staff) or HUB_SEED_STUDENT_PASSWORD (student) in the
terminal session only (never in a committed file).

A student account needs the student to exist already (run
python -m hub.registrar_sync first). Its username defaults to the student ID.
"""
import argparse
import getpass
import os
import sys

from hub import db, security


def read_password(env_name, label):
    """Environment variable first, else a hidden prompt typed twice. Returns None on mismatch."""
    password = os.environ.get(env_name, "")
    if password:
        return password
    password = getpass.getpass(f"New {label} password (hidden): ")
    confirm = getpass.getpass("Type it again: ")
    if password != confirm:
        print("The two passwords did not match. Nothing was created.")
        return None
    return password


def main(argv=None):
    parser = argparse.ArgumentParser(description="Create a staff or student account for the e-Clearance Hub.")
    parser.add_argument("--username", default=None)
    parser.add_argument("--student", default=None,
                        help="create a student-role account linked to this student ID (YYYY-NNNNN)")
    args = parser.parse_args(argv)

    if args.student is not None:
        role, student_id, label, env_name = "student", args.student, "student", "HUB_SEED_STUDENT_PASSWORD"
        if not security.is_valid_student_id(student_id):
            print("Cannot create user: student ID must look like 2025-12345")
            return 1
        username = args.username or student_id
    else:
        role, student_id, label, env_name = "staff", None, "staff", "HUB_SEED_STAFF_PASSWORD"
        username = args.username or os.environ.get("HUB_SEED_STAFF_USERNAME", "staff1")

    problems = security.validate_username(username)
    if problems:
        print("Cannot create user:", "; ".join(problems))
        return 1

    conn = db.connect()
    try:
        db.init_db(conn)
        if role == "student" and not db.student_exists(conn, student_id):
            print("That student is not in the database. Run: python -m hub.registrar_sync")
            return 1
        if db.get_user_by_username(conn, username) is not None:
            print(f"User '{username}' already exists. Nothing changed.")
            return 1

        password = read_password(env_name, label)
        if password is None:
            return 1
        if password.startswith("change-me"):
            print("Refusing a placeholder password. Pick a real one.")
            return 1
        problems = security.validate_password(password)
        if problems:
            print("Cannot create user:", "; ".join(problems))
            return 1

        with conn:
            db.create_user(conn, username, security.hash_password(password), role, student_id)
        print(f"Created {role} user '{username}'.")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main()) 