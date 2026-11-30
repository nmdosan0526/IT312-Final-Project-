"""Create the first staff account without putting a password in Git (R12, R13).

Usage (project root, venv active):
    python -m hub.seed --username staff1

The password is asked at a hidden prompt. For automation you may instead set
HUB_SEED_STAFF_PASSWORD in the terminal session (never in a committed file).
"""
import argparse
import getpass
import os
import sys

from hub import db, security


def main(argv=None):
    parser = argparse.ArgumentParser(description="Create a staff account for the e-Clearance Hub.")
    parser.add_argument("--username", default=os.environ.get("HUB_SEED_STAFF_USERNAME", "staff1"))
    args = parser.parse_args(argv)

    problems = security.validate_username(args.username)
    if problems:
        print("Cannot create user:", "; ".join(problems))
        return 1

    password = os.environ.get("HUB_SEED_STAFF_PASSWORD", "")
    if not password:
        password = getpass.getpass("New staff password (hidden): ")
        confirm = getpass.getpass("Type it again: ")
        if password != confirm:
            print("The two passwords did not match. Nothing was created.")
            return 1

    if password.startswith("change-me"):
        print("Refusing a placeholder password. Pick a real one.")
        return 1
    problems = security.validate_password(password)
    if problems:
        print("Cannot create user:", "; ".join(problems))
        return 1

    conn = db.connect()
    db.init_db(conn)
    if db.get_user_by_username(conn, args.username) is not None:
        print(f"User '{args.username}' already exists. Nothing changed.")
        conn.close()
        return 1

    with conn:
        db.create_user(conn, args.username, security.hash_password(password), "staff")
    print(f"Created staff user '{args.username}'.")
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())