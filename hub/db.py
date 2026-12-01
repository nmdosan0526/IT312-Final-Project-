"""SQLite layer for the DNSC e-Clearance Hub (R13).

Rules this file follows:
  * Every SQL statement uses ? placeholders. No value is ever formatted into SQL text.
  * Table and column names are fixed in this file. They never come from user input.
  * Helper functions do NOT commit. The caller owns the transaction:
        with conn:            # commits on success, rolls back on error
            upsert_student(conn, record)
  * Money is stored as integer centavos (4050 means 40.50) to avoid float errors.
  * Timestamps are UTC ISO-8601 text, which sorts correctly as a string.

Run `python -m hub.db` from the project root to create the database file.
"""
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

# Allow-lists used by the rest of the project. The CHECK constraints in SCHEMA
# below must stay in sync with these values.
PROGRAMS = ("AGRI", "CRIM", "EDMATH", "IS", "IT")
STUDENT_STATUSES = ("ENROLLED", "LOA")
OFFICES = ("registrar", "library", "accounting")
CLEARANCE_VALUES = ("CLEARED", "HOLD")
ROLES = ("student", "staff")

SCHEMA = """
CREATE TABLE IF NOT EXISTS students (
    student_id     TEXT PRIMARY KEY
        CHECK (student_id GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9][0-9][0-9][0-9]'),
    last_name      TEXT NOT NULL,
    first_name     TEXT NOT NULL,
    middle_initial TEXT,
    program_code   TEXT NOT NULL
        CHECK (program_code IN ('AGRI','CRIM','EDMATH','IS','IT')),
    program_name   TEXT,
    year_level     INTEGER NOT NULL CHECK (year_level BETWEEN 1 AND 6),
    email          TEXT,
    status         TEXT NOT NULL CHECK (status IN ('ENROLLED','LOA')),
    updated_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS clearance (
    student_id      TEXT NOT NULL REFERENCES students(student_id),
    office          TEXT NOT NULL CHECK (office IN ('registrar','library','accounting')),
    status          TEXT NOT NULL CHECK (status IN ('CLEARED','HOLD')),
    unreturned_books INTEGER NOT NULL DEFAULT 0 CHECK (unreturned_books >= 0),
    amount_centavos INTEGER NOT NULL DEFAULT 0,
    last_date       TEXT,
    reason          TEXT,
    source_file     TEXT,
    updated_at      TEXT NOT NULL,
    PRIMARY KEY (student_id, office)
);

CREATE TABLE IF NOT EXISTS holds (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id  TEXT NOT NULL REFERENCES students(student_id),
    office      TEXT NOT NULL CHECK (office IN ('registrar','library','accounting')),
    reason      TEXT NOT NULL,
    placed_by   INTEGER NOT NULL REFERENCES users(id),
    placed_at   TEXT NOT NULL,
    released_by INTEGER REFERENCES users(id),
    released_at TEXT
);

CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('student','staff')),
    student_id    TEXT REFERENCES students(student_id),
    active        INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0,1)),
    created_at    TEXT NOT NULL,
    CHECK (role = 'staff' OR student_id IS NOT NULL)
);

CREATE TABLE IF NOT EXISTS tokens (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS used_nonces (
    nonce     TEXT PRIMARY KEY,
    source    TEXT NOT NULL,
    file_name TEXT NOT NULL,
    used_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS import_runs (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at       TEXT NOT NULL,
    finished_at      TEXT,
    source           TEXT NOT NULL,
    file_name        TEXT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'RUNNING'
        CHECK (status IN ('RUNNING','SUCCESS','REJECTED_FILE','ERROR')),
    records_total    INTEGER NOT NULL DEFAULT 0,
    records_accepted INTEGER NOT NULL DEFAULT 0,
    records_rejected INTEGER NOT NULL DEFAULT 0,
    message          TEXT
);

CREATE TABLE IF NOT EXISTS reject_log (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    import_run_id INTEGER NOT NULL REFERENCES import_runs(id),
    source        TEXT NOT NULL,
    record_ref    TEXT NOT NULL,
    reasons       TEXT NOT NULL,
    raw_record    TEXT NOT NULL,
    created_at    TEXT NOT NULL
);
"""

# Fixed allow-list of table names for count_rows(). A table name can never be a
# ? parameter, so we only ever pick from this dictionary and never from user input.
_COUNTABLE_TABLES = {
    "students": "SELECT COUNT(*) FROM students",
    "clearance": "SELECT COUNT(*) FROM clearance",
    "holds": "SELECT COUNT(*) FROM holds",
    "users": "SELECT COUNT(*) FROM users",
    "tokens": "SELECT COUNT(*) FROM tokens",
    "used_nonces": "SELECT COUNT(*) FROM used_nonces",
    "import_runs": "SELECT COUNT(*) FROM import_runs",
    "reject_log": "SELECT COUNT(*) FROM reject_log",
}


def now_iso():
    """Current UTC time as ISO text, e.g. 2026-11-30T05:00:00+00:00."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_db_path():
    """DB path from HUB_DB_PATH (.env). Relative paths are resolved from the project root."""
    raw = os.environ.get("HUB_DB_PATH", "data/hub.db")
    if raw == ":memory:":
        return raw
    path = Path(raw)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return str(path)


def connect(db_path=None):
    """Open a connection. Rows behave like dicts; foreign keys are enforced."""
    path = db_path or get_db_path()
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")  # SQLite ignores foreign keys unless this is set
    return conn


def init_db(conn):
    """Create all tables if they do not exist yet. Safe to run many times."""
    conn.executescript(SCHEMA)
    conn.commit()


def table_names(conn):
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    return [r["name"] for r in rows]


def count_rows(conn, table):
    if table not in _COUNTABLE_TABLES:
        raise ValueError(f"unknown table: {table}")
    return conn.execute(_COUNTABLE_TABLES[table]).fetchone()[0]


# ---------------------------------------------------------------- students

def upsert_student(conn, s):
    """Insert a student, or update it if the student_id already exists."""
    conn.execute(
        """
        INSERT INTO students (student_id, last_name, first_name, middle_initial,
                              program_code, program_name, year_level, email, status, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(student_id) DO UPDATE SET
            last_name = excluded.last_name,
            first_name = excluded.first_name,
            middle_initial = excluded.middle_initial,
            program_code = excluded.program_code,
            program_name = excluded.program_name,
            year_level = excluded.year_level,
            email = excluded.email,
            status = excluded.status,
            updated_at = excluded.updated_at
        """,
        (
            s["student_id"], s["last_name"], s["first_name"], s.get("middle_initial"),
            s["program_code"], s.get("program_name"), s["year_level"], s.get("email"),
            s["status"], now_iso(),
        ),
    )


def get_student(conn, student_id):
    return conn.execute("SELECT * FROM students WHERE student_id = ?", (student_id,)).fetchone()


def student_exists(conn, student_id):
    return conn.execute("SELECT 1 FROM students WHERE student_id = ?", (student_id,)).fetchone() is not None


def list_student_ids(conn):
    rows = conn.execute("SELECT student_id FROM students ORDER BY student_id").fetchall()
    return [r["student_id"] for r in rows]


# --------------------------------------------------------------- clearance

def upsert_clearance(conn, student_id, office, status, unreturned_books=0,
                     amount_centavos=0, last_date=None, reason=None, source_file=None):
    conn.execute(
        """
        INSERT INTO clearance (student_id, office, status, unreturned_books,
                               amount_centavos, last_date, reason, source_file, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(student_id, office) DO UPDATE SET
            status = excluded.status,
            unreturned_books = excluded.unreturned_books,
            amount_centavos = excluded.amount_centavos,
            last_date = excluded.last_date,
            reason = excluded.reason,
            source_file = excluded.source_file,
            updated_at = excluded.updated_at
        """,
        (student_id, office, status, unreturned_books, amount_centavos,
         last_date, reason, source_file, now_iso()),
    )


def list_clearance(conn, student_id):
    return conn.execute(
        "SELECT * FROM clearance WHERE student_id = ? ORDER BY office", (student_id,)
    ).fetchall()


# ------------------------------------------------------------------- holds

def add_hold(conn, student_id, office, reason, placed_by):
    cur = conn.execute(
        "INSERT INTO holds (student_id, office, reason, placed_by, placed_at) VALUES (?, ?, ?, ?, ?)",
        (student_id, office, reason, placed_by, now_iso()),
    )
    return cur.lastrowid


def get_hold(conn, hold_id):
    """One hold (active or released) by its id, or None."""
    return conn.execute("SELECT * FROM holds WHERE id = ?", (hold_id,)).fetchone()


def release_hold(conn, hold_id, released_by):
    """Soft release: the row stays for audit. Returns True if an active hold was released."""
    cur = conn.execute(
        "UPDATE holds SET released_by = ?, released_at = ? WHERE id = ? AND released_at IS NULL",
        (released_by, now_iso(), hold_id),
    )
    return cur.rowcount == 1


def list_active_holds(conn, student_id):
    return conn.execute(
        "SELECT * FROM holds WHERE student_id = ? AND released_at IS NULL ORDER BY id", (student_id,)
    ).fetchall()


# ------------------------------------------------------------------- users

def create_user(conn, username, password_hash, role, student_id=None):
    """password_hash must already be hashed (Step 2.2). Plain passwords never reach this file."""
    cur = conn.execute(
        "INSERT INTO users (username, password_hash, role, student_id, created_at) VALUES (?, ?, ?, ?, ?)",
        (username, password_hash, role, student_id, now_iso()),
    )
    return cur.lastrowid


def get_user_by_username(conn, username):
    return conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()


def get_user_by_id(conn, user_id):
    return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


# ------------------------------------------------------------------ tokens

def store_token(conn, token_hash, user_id, expires_at):
    conn.execute(
        "INSERT INTO tokens (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
        (token_hash, user_id, now_iso(), expires_at),
    )


def get_valid_token(conn, token_hash):
    """Return the token row only if it has not expired."""
    return conn.execute(
        "SELECT * FROM tokens WHERE token_hash = ? AND expires_at > ?", (token_hash, now_iso())
    ).fetchone()


def delete_token(conn, token_hash):
    conn.execute("DELETE FROM tokens WHERE token_hash = ?", (token_hash,))


def delete_expired_tokens(conn):
    cur = conn.execute("DELETE FROM tokens WHERE expires_at <= ?", (now_iso(),))
    return cur.rowcount


# ------------------------------------------------------------------ nonces

def is_nonce_used(conn, nonce):
    return conn.execute("SELECT 1 FROM used_nonces WHERE nonce = ?", (nonce,)).fetchone() is not None


def record_nonce(conn, nonce, source, file_name):
    """Atomically claim a nonce. Returns True if new, False if it was already used (replay)."""
    try:
        conn.execute(
            "INSERT INTO used_nonces (nonce, source, file_name, used_at) VALUES (?, ?, ?, ?)",
            (nonce, source, file_name, now_iso()),
        )
        return True
    except sqlite3.IntegrityError:
        return False


# ------------------------------------------------- import runs and rejects

def start_import_run(conn, source, file_name):
    cur = conn.execute(
        "INSERT INTO import_runs (started_at, source, file_name) VALUES (?, ?, ?)",
        (now_iso(), source, file_name),
    )
    return cur.lastrowid


def finish_import_run(conn, run_id, status, total, accepted, rejected, message=None):
    conn.execute(
        """
        UPDATE import_runs
        SET finished_at = ?, status = ?, records_total = ?, records_accepted = ?,
            records_rejected = ?, message = ?
        WHERE id = ?
        """,
        (now_iso(), status, total, accepted, rejected, message, run_id),
    )


def list_import_runs(conn, limit=20):
    """Newest import runs first. `limit` is bound as a parameter."""
    return conn.execute(
        "SELECT * FROM import_runs ORDER BY id DESC LIMIT ?", (int(limit),)
    ).fetchall()


def add_reject(conn, run_id, source, record_ref, reasons, raw_record):
    """Log one rejected record. `reasons` is a list of ALL reasons that apply, stored as JSON."""
    conn.execute(
        """
        INSERT INTO reject_log (import_run_id, source, record_ref, reasons, raw_record, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (run_id, source, record_ref, json.dumps(list(reasons)),
         json.dumps(raw_record, ensure_ascii=False, default=str), now_iso()),
    )


def list_rejects(conn, run_id):
    return conn.execute(
        "SELECT * FROM reject_log WHERE import_run_id = ? ORDER BY id", (run_id,)
    ).fetchall()


if __name__ == "__main__":
    connection = connect()
    init_db(connection)
    print("Database file:", get_db_path())
    for name in table_names(connection):
        print(f"  table {name:<12} rows: {count_rows(connection, name)}")
    connection.close()