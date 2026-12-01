"""Throwaway sanity check for Step 4.2. Temp folders and temp databases only."""
import csv
import json
import os
import re
import shutil
import tempfile
from collections import Counter
from pathlib import Path
from unittest import mock

os.environ.setdefault("HUB_SECRET_KEY", "test-only-secret-key")

import automate_imports as ai  # noqa: E402
from hub import db, security  # noqa: E402
from importers import writer  # noqa: E402

ROOT = Path(__file__).resolve().parent
TEST_KEY = b"test-only-manifest-key"
STUDENTS = json.loads((ROOT / "registrar_students.json").read_text(encoding="utf-8"))["students"]
ACC = "accounting_balances_2026-11-20.csv"
LIB = "library_export_2026-11-20.xml"
REAL_FILES = (ACC, ACC + ".manifest.json", LIB, LIB + ".manifest.json")


def check(label, condition):
    print(("PASS  " if condition else "FAIL  ") + label)
    if not condition:
        raise SystemExit(1)


def fresh_db(with_students=True):
    conn = db.connect(":memory:")
    db.init_db(conn)
    if with_students:
        with conn:
            for s in STUDENTS:
                db.upsert_student(conn, s)
    return conn


def n(conn, table):
    return db.count_rows(conn, table)


def copy_real(drop):
    for name in REAL_FILES:
        shutil.copyfile(ROOT / "drop_folder" / name, drop / name)


def run(conn, drop, arch, logs, **kw):
    return ai.run_import(conn, drop, arch, logs, console=False, **kw)


def names(folder):
    return sorted(p.name for p in Path(folder).iterdir())


def sha_of(path):
    return security.sha256_hex(Path(path).read_bytes())


def outcomes(summary):
    return Counter(e["outcome"] for e in summary["files"])


def write_signed(folder, name, content, source, nonce, count):
    (folder / name).write_bytes(content)
    manifest = {"file": name, "source": source, "sha256": security.sha256_hex(content),
                "record_count": count, "created_at": "2026-11-20T22:00:00+08:00", "nonce": nonce}
    manifest["signature"] = security.compute_signature(manifest, TEST_KEY)
    (folder / (name + security.MANIFEST_SUFFIX)).write_text(json.dumps(manifest), encoding="utf-8")
    return folder / name


GOOD_XML = (b'<?xml version="1.0" encoding="UTF-8"?><borrowers exported="2026-11-20" branch="X">'
            b'<borrower card="LIB-0001"><name>MORALES, Rhea B.</name><studentNo>2023-59928</studentNo>'
            b'<program>BSA</program><yearLevel>4</yearLevel><email>x@dnsc.edu.ph</email>'
            b'<lastBorrowed>10/27/2026</lastBorrowed><unreturnedBooks>0</unreturnedBooks>'
            b'<unpaidFines>0.00</unpaidFines></borrower></borrowers>')
GOOD_CSV = (b'StudentNo,Name,Term,Assessed,Paid,Balance,LastPaymentDate\r\n'
            b'2023-59928,"Morales, Rhea",1S 2026-2027,"1,500.00",0.00,"1,500.00",\r\n')

# ------------------------------------------------------------------
print("=== Part A: real starter files, temp folders, real HUB_HMAC_KEY ===")
try:
    security.hmac_key()
except RuntimeError as exc:
    print("STOP:", exc)
    raise SystemExit(1)

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    tmp = Path(tmp)
    drop, arch, logs = tmp / "drop", tmp / "archive", tmp / "logs"
    drop.mkdir()
    conn = fresh_db()
    copy_real(drop)
    (drop / ".gitkeep").write_bytes(b"")
    (drop / "notes.txt").write_text("hello", encoding="utf-8")
    (drop / "ghost.csv.manifest.json").write_text("{}", encoding="utf-8")
    (drop / "accounting_balances_2026-11-20 (1).csv").write_text("x", encoding="utf-8")
    link_made = 0
    try:
        os.symlink(tmp / "nowhere", drop / "link.csv")
        link_made = 1
    except (OSError, NotImplementedError, AttributeError):
        print("INFO  (symlinks not allowed on this system; symlink check skipped)")

    s1 = run(conn, drop, arch, logs)
    check("run 1: both files imported", outcomes(s1) == Counter({"imported": 2}) and s1["exit_code"] == 0)
    check("run 1: unrecognised files produce warnings, not imports", len(s1["notes"]) == 3 + link_made)
    check("run 1: stray files stay in the drop folder",
          names(drop) == sorted([".gitkeep", "notes.txt", "ghost.csv.manifest.json",
                                 "accounting_balances_2026-11-20 (1).csv"] + (["link.csv"] if link_made else [])))
    check("run 1: 4 files archived under archive/<stamp>/",
          Path(s1["archive_dir"]).name == s1["stamp"] and names(s1["archive_dir"]) == sorted(REAL_FILES))
    check("run 1: archived bytes are identical to the originals (hash)",
          all(sha_of(Path(s1["archive_dir"]) / f) == sha_of(ROOT / "drop_folder" / f) for f in REAL_FILES))
    check("run 1: database has 65 clearance rows, 6 rejects, 2 nonces, 2 runs",
          (n(conn, "clearance"), n(conn, "reject_log"), n(conn, "used_nonces"), n(conn, "import_runs")) == (65, 6, 2, 2))

    log_text = Path(s1["log_file"]).read_text(encoding="utf-8")
    check("log has START, IMPORTED lines and END",
          "START run" in log_text and f"IMPORTED {LIB}" in log_text and f"IMPORTED {ACC}" in log_text
          and "END (exit code 0)" in log_text)
    check("log is timestamped in UTC (ends with Z)", re.search(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ ", log_text) is not None)
    check("log contains no full student ID", re.search(r"[0-9]{4}-[0-9]{5}", log_text) is None)

    with open(s1["reject_report"], newline="", encoding="utf-8") as f:
        report_rows = list(csv.reader(f))
    report_text = Path(s1["reject_report"]).read_text(encoding="utf-8")
    check("reject report: header + 6 rejected records", len(report_rows) == 7 and report_rows[0][3] == "record_ref")
    check("reject report: refs are LIB-0026..0029, row 41, row 42",
          sorted(r[3] for r in report_rows[1:]) == ["LIB-0026", "LIB-0027", "LIB-0028", "LIB-0029", "row 41", "row 42"])
    check("reject report: LIB-0028 shows its reasons",
          any(r[3] == "LIB-0028" and "invalid date" in r[4] and "BSHM" in r[4] for r in report_rows[1:]))
    check("reject report: no full student ID anywhere", re.search(r"[0-9]{4}-[0-9]{5}", report_text) is None)
    check("reject report: the malformed ID 2026-1234 is masked too",
          "2026-1234" not in report_text and "*******34" in report_text)

    copy_real(drop)
    s2 = run(conn, drop, arch, logs)
    check("run 2 (same files again): both rejected as REPLAY",
          outcomes(s2) == Counter({"rejected": 2}) and {e["code"] for e in s2["files"]} == {"REPLAY"})
    check("run 2: exit code is 1", s2["exit_code"] == 1)
    check("run 2: files quarantined under archive/rejected/<stamp>/",
          Path(s2["quarantine_dir"]).parent.name == "rejected" and names(s2["quarantine_dir"]) == sorted(REAL_FILES))
    check("run 2: nothing new saved", (n(conn, "clearance"), n(conn, "used_nonces")) == (65, 2))
    check("run 2: got its own log file", s2["stamp"] != s1["stamp"] and Path(s2["log_file"]).exists())
    check("run 2: the replayed files left the drop folder", ACC not in names(drop) and LIB not in names(drop))

    shutil.copyfile(ROOT / "tamper_tests" / ACC, drop / ACC)
    shutil.copyfile(ROOT / "tamper_tests" / (ACC + ".manifest.json"), drop / (ACC + ".manifest.json"))
    s3 = run(conn, drop, arch, logs)
    check("run 3 (tamper file): rejected as HASH_MISMATCH and quarantined",
          outcomes(s3) == Counter({"rejected": 1}) and s3["files"][0]["code"] == "HASH_MISMATCH"
          and s3["quarantine_dir"] is not None)
    check("run 3: nothing saved, no nonce used", (n(conn, "clearance"), n(conn, "used_nonces")) == (65, 2))
    check("run 3: import_runs = 2 SUCCESS + 4 REJECTED_FILE",
          Counter(r["status"] for r in conn.execute("SELECT status FROM import_runs"))
          == Counter({"SUCCESS": 2, "REJECTED_FILE": 3}))
    check("lock file is gone after every run", not (logs / ai.LOCK_NAME).exists())

    print("\n-- dry run --")
    conn2 = fresh_db()
    drop2 = tmp / "drop2"
    drop2.mkdir()
    copy_real(drop2)
    d = run(conn2, drop2, arch, logs, dry_run=True)
    check("dry run: both files would import", outcomes(d) == Counter({"would_import": 2}) and d["exit_code"] == 0)
    check("dry run: files not moved", names(drop2) == sorted(REAL_FILES))
    check("dry run: nothing written to the database",
          (n(conn2, "import_runs"), n(conn2, "used_nonces"), n(conn2, "clearance")) == (0, 0, 0))
    check("dry run: no archive folder created", d["archive_dir"] is None and d["reject_report"] is None)

    drop3 = tmp / "drop3"
    drop3.mkdir()
    shutil.copyfile(ROOT / "tamper_tests" / ACC, drop3 / ACC)
    shutil.copyfile(ROOT / "tamper_tests" / (ACC + ".manifest.json"), drop3 / (ACC + ".manifest.json"))
    d = run(conn2, drop3, arch, logs, dry_run=True)
    check("dry run on the tamper file: would reject HASH_MISMATCH, exit 1",
          d["files"][0]["outcome"] == "would_reject" and d["files"][0]["code"] == "HASH_MISMATCH" and d["exit_code"] == 1)

# ------------------------------------------------------------------
print("\n=== Part B: synthetic files (test-only key), failures, lock, helpers ===")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    tmp = Path(tmp)
    arch, logs = tmp / "archive", tmp / "logs"

    # B1: data file arrives before its manifest
    c = fresh_db()
    drop = tmp / "b1"
    drop.mkdir()
    (drop / LIB).write_bytes(GOOD_XML)
    s = run(c, drop, arch, logs, key=TEST_KEY)
    check("no manifest yet: rejected as MANIFEST_MISSING", s["files"][0]["code"] == "MANIFEST_MISSING")
    check("file is LEFT in the drop folder (nothing moved)",
          names(drop) == [LIB] and s["archive_dir"] is None and s["quarantine_dir"] is None)
    write_signed(drop, LIB, GOOD_XML, "library", "d1" * 16, 1)
    s = run(c, drop, arch, logs, key=TEST_KEY)
    check("manifest arrives: next run imports the file", outcomes(s) == Counter({"imported": 1}) and names(drop) == [])
    check("its nonce is now used", db.is_nonce_used(c, "d1" * 16))

    # B2: a crash on one file does not stop the other
    c = fresh_db()
    drop = tmp / "b2"
    drop.mkdir()
    write_signed(drop, ACC, GOOD_CSV, "accounting", "d2" * 16, 1)
    write_signed(drop, LIB, GOOD_XML, "library", "d3" * 16, 1)
    real_import = writer.import_file

    def boom(conn_, path, source, key=None):
        if source == "accounting":
            raise RuntimeError("simulated crash")
        return real_import(conn_, path, source, key=key)

    with mock.patch.object(writer, "import_file", boom):
        s = run(c, drop, arch, logs, key=TEST_KEY)
    by_file = {e["file"]: e for e in s["files"]}
    check("crash: accounting file logged as crashed", by_file[ACC]["outcome"] == "crashed")
    check("crash: library file was still imported", by_file[LIB]["outcome"] == "imported")
    check("crash: crashed file and its manifest stay in the drop folder",
          names(drop) == [ACC, ACC + ".manifest.json"])
    check("crash: exit code 1 and the log says CRASH", s["exit_code"] == 1 and "CRASH" in Path(s["log_file"]).read_text(encoding="utf-8"))
    check("crash: nonce of the crashed file is unused", not db.is_nonce_used(c, "d2" * 16))

    # B3: empty masterlist
    c = fresh_db(with_students=False)
    drop = tmp / "b3"
    drop.mkdir()
    write_signed(drop, LIB, GOOD_XML, "library", "d4" * 16, 1)
    s = run(c, drop, arch, logs, key=TEST_KEY)
    check("empty masterlist: outcome error / NO_MASTERLIST, file left in place",
          s["files"][0]["outcome"] == "error" and s["files"][0]["code"] == "NO_MASTERLIST" and LIB in names(drop))

    # B4: lock file
    c = fresh_db()
    drop = tmp / "b4"
    drop.mkdir()
    (logs / ai.LOCK_NAME).write_text("12345", encoding="utf-8")
    try:
        run(c, drop, arch, logs, key=TEST_KEY)
        check("a held lock must stop the run", False)
    except ai.LockBusy:
        check("a held lock stops a second run (LockBusy)", True)
    check("the other run's lock file was not deleted", (logs / ai.LOCK_NAME).exists())
    (logs / ai.LOCK_NAME).unlink()
    s = run(c, drop, arch, logs, key=TEST_KEY)
    check("empty drop folder: nothing to do, exit code 0", s["files"] == [] and s["exit_code"] == 0)
    check("lock is released after a normal run", not (logs / ai.LOCK_NAME).exists())

    # B5: helpers
    check("disposition SUCCESS -> archive", ai.disposition({"status": "SUCCESS", "code": None}) == "archive")
    check("disposition HASH_MISMATCH -> quarantine", ai.disposition({"status": "REJECTED_FILE", "code": "HASH_MISMATCH"}) == "quarantine")
    check("disposition REPLAY -> quarantine", ai.disposition({"status": "REJECTED_FILE", "code": "REPLAY"}) == "quarantine")
    check("disposition MANIFEST_MISSING -> leave", ai.disposition({"status": "REJECTED_FILE", "code": "MANIFEST_MISSING"}) == "leave")
    check("disposition ERROR -> leave", ai.disposition({"status": "ERROR", "code": "NO_MASTERLIST"}) == "leave")
    for risky in ("=1+1", "+cmd", "-2+3", "@SUM(A1)"):
        check(f"csv_safe neutralises {risky!r}", ai.csv_safe(risky) == "'" + risky)
    check("csv_safe leaves normal text alone", ai.csv_safe("LIB-0001") == "LIB-0001")
    check("clean_text removes control characters and cuts length",
          ai.clean_text("a\nb\x00c", 10) == "a?b?c" and len(ai.clean_text("x" * 500, 120)) == 120)
    check("masked_raw masks a malformed studentNo", "*******34" in ai.masked_raw('{"studentNo": "2026-1234"}'))
    check("masked_raw masks a good StudentNo", ai.masked_raw('{"StudentNo": "2023-59928"}').count("2023-***28") == 1)

    # B6: the command-line entrance
    saved = {k: os.environ.get(k) for k in ("HUB_HMAC_KEY", "HUB_DB_PATH")}
    try:
        args = ["--archive", str(tmp / "m_arch"), "--logs", str(tmp / "m_logs"), "--quiet"]
        os.environ["HUB_HMAC_KEY"] = ""
        check("main: missing HUB_HMAC_KEY -> exit 2",
              ai.main(["--drop", str(tmp / "m_drop")] + args) == ai.EXIT_CONFIG)
        os.environ["HUB_HMAC_KEY"] = TEST_KEY.decode()
        check("main: drop folder missing -> exit 2",
              ai.main(["--drop", str(tmp / "m_drop")] + args) == ai.EXIT_CONFIG)

        dbfile = tmp / "main.db"
        c = db.connect(str(dbfile))
        db.init_db(c)
        with c:
            for st in STUDENTS:
                db.upsert_student(c, st)
        c.close()
        drop = tmp / "m_drop"
        drop.mkdir()
        write_signed(drop, LIB, GOOD_XML, "library", "d5" * 16, 1)
        os.environ["HUB_DB_PATH"] = str(dbfile)
        code = ai.main(["--drop", str(drop)] + args)
        check("main: full run exits 0 and moves the file", code == 0 and names(drop) == [])
        c = db.connect(str(dbfile))
        check("main: result is in the temp database", n(c, "clearance") == 1 and db.is_nonce_used(c, "d5" * 16))
        c.close()
    finally:
        for key_name, value in saved.items():
            if value is None:
                os.environ.pop(key_name, None)
            else:
                os.environ[key_name] = value

print("\nALL CHECKS PASSED")
