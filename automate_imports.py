"""Drop-folder automation (R1).

For every recognised file in the drop folder:
  1. importers.writer.import_file verifies the manifest FIRST (keys, filename, HMAC, SHA-256, nonce)
  2. only then is the file parsed, mapped and saved (one transaction, nonce claimed at the end)
  3. the file and its manifest are moved: success -> archive/<stamp>/,
     rejected -> archive/rejected/<stamp>/, retryable problems -> left in the drop folder
  4. a timestamped log (logs/import_<stamp>.log) and a masked reject report
     (logs/rejects_<stamp>.csv) are written

Usage (project root, venv active):
    python automate_imports.py             real run
    python automate_imports.py --dry-run   verify only: no database writes, no moves

Exit codes: 0 all good / nothing to do, 1 a file was rejected, left or crashed,
            2 configuration problem, 3 another run is active.
"""
import argparse
import csv
import json
import logging
import os
import re
import shutil
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from hub import db, security
from importers import writer

ROOT = Path(__file__).resolve().parent

FILE_PATTERNS = (
    ("accounting", re.compile(r"accounting_balances_[0-9]{4}-[0-9]{2}-[0-9]{2}\.csv")),
    ("library", re.compile(r"library_export_[0-9]{4}-[0-9]{2}-[0-9]{2}\.xml")),
)
LEAVE_IN_PLACE_CODES = ("MANIFEST_MISSING",)
SUCCESS_OUTCOMES = ("imported", "would_import")
LOCK_NAME = ".automate_imports.lock"

EXIT_OK, EXIT_PROBLEM, EXIT_CONFIG, EXIT_BUSY = 0, 1, 2, 3


class LockBusy(Exception):
    """Another run holds the lock file."""


class RunLock:
    """Exclusive lock file: os.open with O_EXCL fails if the file already exists."""

    def __init__(self, path):
        self.path = Path(path)

    def __enter__(self):
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise LockBusy(f"another import run seems to be active ({self.path.name} exists). "
                           "If no run is active, delete that file and try again.")
        with os.fdopen(fd, "w") as f:
            f.write(str(os.getpid()))
        return self

    def __exit__(self, *exc_info):
        try:
            self.path.unlink()
        except OSError:
            pass


# ----------------------------------------------------------------- helpers

def clean_text(value, limit):
    """Printable, single-line, length-limited text for logs (file names can come from attackers)."""
    text = "" if value is None else str(value)
    text = "".join(ch if ch.isprintable() else "?" for ch in text)
    return text[:limit]


def csv_safe(text):
    """Stop spreadsheet formula injection: a leading = + - @ (or tab/CR) gets a ' in front."""
    text = str(text)
    if text and text[0] in "=+-@\t\r":
        return "'" + text
    return text


def masked_raw(raw_json):
    """Mask the student number field directly (handles malformed IDs), then any well-formed ID in the text."""
    try:
        data = json.loads(raw_json)
    except ValueError:
        return security.mask_ids_in_text(raw_json)
    if isinstance(data, dict):
        for key in ("studentNo", "StudentNo", "student_id"):
            if isinstance(data.get(key), str):
                data[key] = security.mask_student_id(data[key])
    return security.mask_ids_in_text(json.dumps(data, ensure_ascii=False))


def disposition(result):
    """Where a file goes after the writer returned: 'archive', 'quarantine' or 'leave'."""
    if result["status"] == "SUCCESS":
        return "archive"
    if result["status"] == "REJECTED_FILE" and result["code"] not in LEAVE_IN_PLACE_CODES:
        return "quarantine"
    return "leave"


def new_stamp(logs_dir):
    """UTC timestamp such as 20261201T103000Z, made unique if a log with that stamp already exists."""
    base = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    stamp, n = base, 1
    while (logs_dir / f"import_{stamp}.log").exists():
        n += 1
        stamp = f"{base}-{n}"
    return stamp


def make_unique_dir(base, stamp):
    target, n = base / stamp, 1
    while target.exists():
        n += 1
        target = base / f"{stamp}-{n}"
    target.mkdir(parents=True)
    return target


def move_pair(data_path, target_dir):
    """Move the data file and its manifest, keeping their names. Bytes are never rewritten."""
    for p in (data_path, Path(security.manifest_path_for(data_path))):
        if p.exists():
            shutil.move(str(p), str(target_dir / p.name))


def make_logger(log_path, console):
    logger = logging.getLogger(f"automate_imports.{time.monotonic_ns()}")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    formatter = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%Y-%m-%dT%H:%M:%SZ")
    formatter.converter = time.gmtime           # timestamps in UTC (D13)
    handlers = [logging.FileHandler(log_path, encoding="utf-8")]
    if console:
        handlers.append(logging.StreamHandler(sys.stdout))
    for handler in handlers:
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    return logger


def close_logger(logger):
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)


# -------------------------------------------------------------------- scan

def scan_drop_folder(drop_dir):
    """Return (files, notes). files = [(path, source)] sorted by name; notes = [(level, message)]."""
    files, notes = [], []
    names = sorted(os.listdir(drop_dir))
    present = set(names)
    for name in names:
        if name.startswith("."):
            continue
        path = drop_dir / name
        safe = clean_text(name, 120)
        if path.is_symlink() or not path.is_file():
            notes.append(("WARNING", f"ignored (not a regular file): {safe}"))
            continue
        if name.endswith(security.MANIFEST_SUFFIX):
            if name[:-len(security.MANIFEST_SUFFIX)] not in present:
                notes.append(("WARNING", f"manifest without a data file: {safe}"))
            continue
        source = next((s for s, pattern in FILE_PATTERNS if pattern.fullmatch(name)), None)
        if source is None:
            notes.append(("WARNING", f"ignored (name not recognised): {safe}"))
            continue
        if Path(security.manifest_path_for(path)).is_symlink():
            notes.append(("WARNING", f"ignored (its manifest is a symlink): {safe}"))
            continue
        files.append((path, source))
    return files, notes


# ------------------------------------------------------------- one file

def _process_one(conn, path, source, key, dry_run, logger):
    """Verify (and unless dry-run, import) one file. Returns (entry, writer_result_or_None)."""
    name = clean_text(path.name, 120)
    entry = {"file": name, "source": source, "outcome": None, "code": None, "moved_to": None}
    logger.info("FOUND %s (source: %s)", name, source)
    try:
        if dry_run:
            try:
                manifest, _ = security.verify_manifest(conn, path, key=key, expected_source=source)
            except security.ManifestError as exc:
                entry.update(outcome="would_reject", code=exc.code)
                logger.warning("DRY-RUN would REJECT %s [%s]: %s", name, exc.code, clean_text(exc.message, 300))
            else:
                entry["outcome"] = "would_import"
                logger.info("DRY-RUN OK %s: signature, hash and nonce are fine; %d records signed",
                            name, manifest["record_count"])
            return entry, None
        result = writer.import_file(conn, path, source, key=key)
    except Exception as exc:            # a bug or crash on ONE file must not stop the others (D82)
        entry.update(outcome="crashed", code=type(exc).__name__)
        logger.error("CRASH %s: %s: %s (import rolled back; file left in place; nonce unused)",
                     name, type(exc).__name__, clean_text(exc, 200))
        return entry, None

    entry["code"] = result["code"]
    if result["status"] == "SUCCESS":
        entry["outcome"] = "imported"
        logger.info("IMPORTED %s: %d records, %d accepted, %d rejected (import run %d)",
                    name, result["total"], result["accepted"], result["rejected"], result["run_id"])
        for w in result["warnings"]:
            logger.warning("  warning %s: %s", w["record_ref"], clean_text(w["message"], 200))
    elif result["status"] == "REJECTED_FILE":
        entry["outcome"] = "rejected"
        logger.warning("REJECTED %s [%s]: %s", name, result["code"], result["message"])
    else:
        entry["outcome"] = "error"
        logger.error("ERROR %s [%s]: %s", name, result["code"], result["message"])
    return entry, result


# --------------------------------------------------------- reject report

def write_reject_report(conn, runs, logs_dir, stamp):
    """Write logs/rejects_<stamp>.csv from the reject_log table. IDs are masked (R16)."""
    rows = []
    for run_id, source, file_name in runs:
        for rej in db.list_rejects(conn, run_id):
            reasons = " | ".join(json.loads(rej["reasons"]))
            rows.append([run_id, source, file_name, rej["record_ref"], reasons, masked_raw(rej["raw_record"])])
    if not rows:
        return None
    path = logs_dir / f"rejects_{stamp}.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        out = csv.writer(f)
        out.writerow(["import_run", "source", "file", "record_ref", "reasons", "raw_record_masked"])
        for row in rows:
            out.writerow([csv_safe(security.mask_ids_in_text(str(x))) for x in row])
    return path


# ---------------------------------------------------------------- the run

def run_import(conn, drop_dir, archive_dir, logs_dir, key=None, dry_run=False, console=True):
    """Process the whole drop folder once. Returns a summary dict (includes 'exit_code').
    Raises LockBusy if another run is active."""
    drop_dir, archive_dir, logs_dir = Path(drop_dir), Path(archive_dir), Path(logs_dir)
    logs_dir.mkdir(parents=True, exist_ok=True)
    with RunLock(logs_dir / LOCK_NAME):
        return _run_locked(conn, drop_dir, archive_dir, logs_dir, key, dry_run, console)


def _run_locked(conn, drop_dir, archive_dir, logs_dir, key, dry_run, console):
    stamp = new_stamp(logs_dir)
    log_path = logs_dir / f"import_{stamp}.log"
    logger = make_logger(log_path, console)
    summary = {"stamp": stamp, "log_file": str(log_path), "dry_run": dry_run, "files": [], "notes": [],
               "archive_dir": None, "quarantine_dir": None, "reject_report": None,
               "move_errors": 0, "exit_code": EXIT_OK}
    imported_runs, dirs = [], {}
    try:
        logger.info("START run %s%s (drop folder: %s)", stamp, " [DRY RUN]" if dry_run else "", drop_dir.name)
        files, notes = scan_drop_folder(drop_dir)
        for _level, message in notes:
            logger.warning(message)
            summary["notes"].append(message)
        if not files:
            logger.info("nothing to import")

        for path, source in files:
            entry, result = _process_one(conn, path, source, key, dry_run, logger)
            summary["files"].append(entry)
            if dry_run:
                continue
            if result is not None and result["status"] == "SUCCESS":
                imported_runs.append((result["run_id"], source, entry["file"]))
            action = disposition(result) if result is not None else "leave"
            if action == "leave":
                logger.info("LEFT IN PLACE %s (it can be retried on the next run)", entry["file"])
                continue
            try:
                if action not in dirs:
                    base = archive_dir if action == "archive" else archive_dir / "rejected"
                    dirs[action] = make_unique_dir(base, stamp)
                move_pair(path, dirs[action])
                entry["moved_to"] = str(dirs[action])
                logger.info("%s %s -> %s", "ARCHIVED" if action == "archive" else "QUARANTINED",
                            entry["file"], dirs[action])
            except OSError as exc:
                summary["move_errors"] += 1
                logger.error("MOVE FAILED for %s: %s", entry["file"], clean_text(exc, 200))

        if "archive" in dirs:
            summary["archive_dir"] = str(dirs["archive"])
        if "quarantine" in dirs:
            summary["quarantine_dir"] = str(dirs["quarantine"])

        if not dry_run and imported_runs:
            try:
                report = write_reject_report(conn, imported_runs, logs_dir, stamp)
                if report is not None:
                    summary["reject_report"] = str(report)
                    logger.info("REJECT REPORT written: %s (student IDs masked)", report.name)
            except OSError as exc:
                logger.error("could not write the reject report: %s", clean_text(exc, 200))

        counts = Counter(e["outcome"] for e in summary["files"])
        logger.info("SUMMARY: %s", ", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "no files")
        problem = summary["move_errors"] or any(e["outcome"] not in SUCCESS_OUTCOMES for e in summary["files"])
        summary["exit_code"] = EXIT_PROBLEM if problem else EXIT_OK
        logger.info("END (exit code %d)", summary["exit_code"])
    finally:
        close_logger(logger)
    return summary


# ---------------------------------------------------------------------- CLI

def _env_path(name, default):
    raw = os.environ.get(name)
    if not raw:
        return ROOT / default
    p = Path(raw)
    return p if p.is_absolute() else ROOT / p


def main(argv=None):
    parser = argparse.ArgumentParser(description="Import signed office files from the drop folder.")
    parser.add_argument("--drop", help="drop folder (default: HUB_DROP_DIR or drop_folder)")
    parser.add_argument("--archive", help="archive folder (default: HUB_ARCHIVE_DIR or archive)")
    parser.add_argument("--logs", help="log folder (default: HUB_LOG_DIR or logs)")
    parser.add_argument("--dry-run", action="store_true", help="verify only; write and move nothing")
    parser.add_argument("--quiet", action="store_true", help="do not echo log lines to the screen")
    args = parser.parse_args(argv)

    drop = Path(args.drop) if args.drop else _env_path("HUB_DROP_DIR", "drop_folder")
    archive = Path(args.archive) if args.archive else _env_path("HUB_ARCHIVE_DIR", "archive")
    logs = Path(args.logs) if args.logs else _env_path("HUB_LOG_DIR", "logs")

    try:
        security.hmac_key()
    except RuntimeError as exc:
        print("Configuration problem:", exc)
        return EXIT_CONFIG
    if not drop.is_dir():
        print(f"Configuration problem: drop folder not found: {drop}")
        return EXIT_CONFIG

    conn = db.connect()
    try:
        db.init_db(conn)
        summary = run_import(conn, drop, archive, logs, dry_run=args.dry_run, console=not args.quiet)
    except LockBusy as exc:
        print(exc)
        return EXIT_BUSY
    finally:
        conn.close()

    print(f"\nLog file: {summary['log_file']}")
    if summary["reject_report"]:
        print(f"Reject report: {summary['reject_report']}")
    return summary["exit_code"]


if __name__ == "__main__":
    sys.exit(main())