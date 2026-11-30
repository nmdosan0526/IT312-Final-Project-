"""Throwaway sanity check for Step 4.1c. In-memory databases only; data/hub.db is never touched.
Part A uses your real drop_folder files and the real HUB_HMAC_KEY from .env."""
import json
import os
import re
import tempfile
from collections import Counter
from pathlib import Path
from unittest import mock

os.environ.setdefault("HUB_SECRET_KEY", "test-only-secret-key")

from hub import clearance, db, security  # noqa: E402
from importers import writer  # noqa: E402

ROOT = Path(__file__).resolve().parent
TEST_KEY = b"test-only-manifest-key"
STUDENTS = json.loads((ROOT / "registrar_students.json").read_text(encoding="utf-8"))["students"]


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


# ------------------------------------------------------------------
print("=== Part A: real starter files through the writer ===")
try:
    security.hmac_key()
except RuntimeError as exc:
    print("STOP:", exc)
    raise SystemExit(1)

lib_path = ROOT / "drop_folder" / "library_export_2026-11-20.xml"
acc_path = ROOT / "drop_folder" / "accounting_balances_2026-11-20.csv"
tam_path = ROOT / "tamper_tests" / "accounting_balances_2026-11-20.csv"
conn = fresh_db()
check("40 students loaded as the masterlist", n(conn, "students") == 40)

r = writer.import_file(conn, lib_path, "library")
check("library import: SUCCESS, 29 total, 25 accepted, 4 rejected",
      r["status"] == "SUCCESS" and (r["total"], r["accepted"], r["rejected"]) == (29, 25, 4))
lib_run = r["run_id"]
check("25 library clearance rows saved", n(conn, "clearance") == 25)
check("4 reject_log rows saved", n(conn, "reject_log") == 4)
check("nonce claimed after success", n(conn, "used_nonces") == 1)
rejects = {x["record_ref"]: json.loads(x["reasons"]) for x in db.list_rejects(conn, lib_run)}
check("LIB-0028 stored with all 3 reasons", len(rejects["LIB-0028"]) == 3)
check("LIB-0029 stored with both reasons", len(rejects["LIB-0029"]) == 2)
run = conn.execute("SELECT status, records_total, records_accepted, records_rejected FROM import_runs WHERE id = ?",
                   (lib_run,)).fetchone()
check("import_runs row is complete", tuple(run) == ("SUCCESS", 29, 25, 4))

r = writer.import_file(conn, lib_path, "library")
check("same library file again -> REJECTED_FILE / REPLAY", r["status"] == "REJECTED_FILE" and r["code"] == "REPLAY")
check("replay wrote nothing new", n(conn, "clearance") == 25 and n(conn, "reject_log") == 4 and n(conn, "used_nonces") == 1)
logged = conn.execute("SELECT status, message FROM import_runs WHERE id = ?", (r["run_id"],)).fetchone()
check("replay was logged in import_runs", logged["status"] == "REJECTED_FILE" and logged["message"].startswith("REPLAY"))

r = writer.import_file(conn, acc_path, "library")
check("accounting file offered as library -> SOURCE_MISMATCH", r["code"] == "SOURCE_MISMATCH")

r = writer.import_file(conn, acc_path, "accounting")
check("accounting import: SUCCESS, 42 total, 40 accepted, 2 rejected",
      r["status"] == "SUCCESS" and (r["total"], r["accepted"], r["rejected"]) == (42, 40, 2))
check("65 clearance rows (25 library + 40 accounting)", n(conn, "clearance") == 65)
check("6 reject rows (4 + 2)", n(conn, "reject_log") == 6)
check("2 nonces claimed", n(conn, "used_nonces") == 2)

r = writer.import_file(conn, tam_path, "accounting")
check("tampered file -> REJECTED_FILE / HASH_MISMATCH", r["status"] == "REJECTED_FILE" and r["code"] == "HASH_MISMATCH")
check("tampered file wrote nothing and used no nonce", n(conn, "clearance") == 65 and n(conn, "used_nonces") == 2)

statuses = Counter(x["status"] for x in conn.execute("SELECT status FROM import_runs"))
check("import_runs: 2 SUCCESS + 3 REJECTED_FILE", statuses == Counter({"SUCCESS": 2, "REJECTED_FILE": 3}))
try:
    writer.import_file(conn, lib_path, "payroll")
    check("unknown expected_source must raise", False)
except ValueError:
    check("unknown expected_source raises ValueError", True)

print("INFO  masked reject log as an export would show it (R16):")
for x in db.list_rejects(conn, lib_run):
    masked = security.mask_ids_in_text(x["raw_record"])
    print("     ", x["record_ref"], masked[:110])
    check(f"{x['record_ref']}: no full ID after masking", re.search(r"[0-9]{4}-[0-9]{5}", masked) is None)
real_conn = conn

# ------------------------------------------------------------------
print("\n=== Part B: forged, malformed and crashing imports (test-only key) ===")
GOOD_XML = (b'<?xml version="1.0" encoding="UTF-8"?><borrowers exported="2026-11-20" branch="X">'
            b'<borrower card="LIB-0001"><name>MORALES, Rhea B.</name><studentNo>2023-59928</studentNo>'
            b'<program>BSA</program><yearLevel>4</yearLevel><email>x@dnsc.edu.ph</email>'
            b'<lastBorrowed>10/27/2026</lastBorrowed><unreturnedBooks>0</unreturnedBooks>'
            b'<unpaidFines>0.00</unpaidFines></borrower></borrowers>')
XXE = (b'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
       b'<borrowers><borrower card="LIB-0001">&x;</borrower></borrowers>')


def write_signed(folder, name, content, source, nonce, count):
    (folder / name).write_bytes(content)
    manifest = {"file": name, "source": source, "sha256": security.sha256_hex(content),
                "record_count": count, "created_at": "2026-11-20T22:00:00+08:00", "nonce": nonce}
    manifest["signature"] = security.compute_signature(manifest, TEST_KEY)
    (folder / (name + security.MANIFEST_SUFFIX)).write_text(json.dumps(manifest), encoding="utf-8")
    return folder / name


with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)

    c = fresh_db()
    p = write_signed(tmp, "good.xml", GOOD_XML, "library", "a1" * 16, 1)
    r = writer.import_file(c, p, "library", key=TEST_KEY)
    check("good signed file: SUCCESS, 1 accepted", r["status"] == "SUCCESS" and r["accepted"] == 1)
    check("its nonce is now used", db.is_nonce_used(c, "a1" * 16))

    c = fresh_db()
    p = write_signed(tmp, "count.xml", GOOD_XML, "library", "a2" * 16, 2)
    r = writer.import_file(c, p, "library", key=TEST_KEY)
    check("signed count 2 but 1 record parsed -> COUNT_MISMATCH", r["code"] == "COUNT_MISMATCH")
    check("nothing saved, nonce NOT used", n(c, "clearance") == 0 and not db.is_nonce_used(c, "a2" * 16))

    c = fresh_db()
    p = write_signed(tmp, "xxe.xml", XXE, "library", "a3" * 16, 1)
    r = writer.import_file(c, p, "library", key=TEST_KEY)
    check("correctly SIGNED file with XXE -> XML_FORBIDDEN", r["code"] == "XML_FORBIDDEN")
    check("nonce NOT used", not db.is_nonce_used(c, "a3" * 16))

    c = fresh_db()
    p = write_signed(tmp, "bad.xml", b"<borrowers><borrower>", "library", "a4" * 16, 0)
    check("signed but malformed XML -> XML_BAD", writer.import_file(c, p, "library", key=TEST_KEY)["code"] == "XML_BAD")

    c = fresh_db()
    p = write_signed(tmp, "hdr.csv", b"A,B\r\n1,2\r\n", "accounting", "a5" * 16, 1)
    check("signed CSV with wrong header -> CSV_BAD_HEADER",
          writer.import_file(c, p, "accounting", key=TEST_KEY)["code"] == "CSV_BAD_HEADER")

    c = fresh_db()
    p = write_signed(tmp, "key.xml", GOOD_XML, "library", "a6" * 16, 1)
    check("wrong signing key -> BAD_SIGNATURE",
          writer.import_file(c, p, "library", key=b"attacker-key")["code"] == "BAD_SIGNATURE")

    c = fresh_db(with_students=False)
    p = write_signed(tmp, "nomaster.xml", GOOD_XML, "library", "a7" * 16, 1)
    r = writer.import_file(c, p, "library", key=TEST_KEY)
    check("empty masterlist -> ERROR / NO_MASTERLIST", r["status"] == "ERROR" and r["code"] == "NO_MASTERLIST")
    check("nothing saved, nonce NOT used", n(c, "clearance") == 0 and not db.is_nonce_used(c, "a7" * 16))

    # Simulated race: another import claims the nonce first.
    c = fresh_db()
    p = write_signed(tmp, "race.xml", GOOD_XML, "library", "a8" * 16, 1)
    with mock.patch.object(db, "record_nonce", return_value=False):
        r = writer.import_file(c, p, "library", key=TEST_KEY)
    check("lost nonce race -> REJECTED_FILE / REPLAY", r["status"] == "REJECTED_FILE" and r["code"] == "REPLAY")
    check("race loser rolled back ALL writes", n(c, "clearance") == 0 and n(c, "reject_log") == 0)

# Simulated crash in the middle of saving, using the REAL library file and key.
c = fresh_db()
calls = {"n": 0}
real_upsert = db.upsert_clearance


def flaky(*args, **kwargs):
    calls["n"] += 1
    if calls["n"] == 4:
        raise RuntimeError("simulated crash")
    return real_upsert(*args, **kwargs)


with mock.patch.object(db, "upsert_clearance", flaky):
    try:
        writer.import_file(c, lib_path, "library")
        check("crash must propagate", False)
    except RuntimeError:
        check("a crash in the middle propagates (it is not hidden)", True)
check("crash rolled back: 0 clearance rows, 0 runs, nonce unused",
      n(c, "clearance") == 0 and n(c, "import_runs") == 0 and n(c, "used_nonces") == 0)
r = writer.import_file(c, lib_path, "library")
check("after the crash the same file imports fine (retry-safe)", r["status"] == "SUCCESS" and n(c, "clearance") == 25)

# ------------------------------------------------------------------
print("\n=== Part C: overall clearance rule (real data from Part A) ===")
for value, text in ((4050, "40.50"), (150000, "1500.00"), (-50000, "-500.00"), (0, "0.00"), (5, "0.05")):
    check(f"format_centavos({value}) = {text}", clearance.format_centavos(value) == text)

check("unknown student -> None", clearance.compute_overall(real_conn, "2099-00000") is None)

loa = clearance.compute_overall(real_conn, "2025-81367")
check("LOA student: overall NOT_APPLICABLE_LOA", loa["overall"] == "NOT_APPLICABLE_LOA")
check("LOA student: library office is still HOLD, accounting CLEARED",
      loa["offices"]["library"]["status"] == "HOLD" and loa["offices"]["accounting"]["status"] == "CLEARED")
lib_item = next(o for o in loa["outstanding"] if o["office"] == "library")
check("LOA student: the 40.50 debt and 1 book stay visible",
      lib_item["amount"] == "40.50" and lib_item["unreturned_books"] == 1)
check("LOA reason mentions leave of absence", "leave of absence" in loa["reason"])

rhea = clearance.compute_overall(real_conn, "2023-59928")
check("2023-59928: library CLEARED (first record kept), accounting HOLD 1500.00, overall HOLD",
      rhea["offices"]["library"]["status"] == "CLEARED" and rhea["offices"]["accounting"]["amount"] == "1500.00"
      and rhea["overall"] == "HOLD")

navarro = clearance.compute_overall(real_conn, "2026-29417")
check("2026-29417: all offices clear -> CLEARED", navarro["overall"] == "CLEARED" and navarro["outstanding"] == [])

santos = clearance.compute_overall(real_conn, "2024-41355")
check("2024-41355: no library row -> CLEARED 'no library record'; overall CLEARED",
      santos["offices"]["library"]["reason"] == "no library record" and santos["overall"] == "CLEARED")

everyone = clearance.compute_all(real_conn)
tally = Counter(x["overall"] for x in everyone)
print("INFO  overall results for all 40 students:", dict(tally))
check("40 results, all values allowed", len(everyone) == 40 and set(tally) <= set(clearance.OVERALL_VALUES))
check("exactly one NOT_APPLICABLE_LOA", tally["NOT_APPLICABLE_LOA"] == 1)
check("no PENDING (accounting covered all 40 students)", tally["PENDING"] == 0)

# PENDING and manual holds on a database with students but no imports.
c = fresh_db()
with c:
    staff_id = db.create_user(c, "staff1", "fakehash", "staff")
p = clearance.compute_overall(c, "2026-29417")
check("no imports yet: library CLEARED, accounting PENDING, overall PENDING",
      p["offices"]["library"]["status"] == "CLEARED" and p["offices"]["accounting"]["status"] == "PENDING"
      and p["overall"] == "PENDING")
with c:
    hold_id = db.add_hold(c, "2026-29417", "registrar", "Missing TOR", staff_id)
h = clearance.compute_overall(c, "2026-29417")
check("manual hold + PENDING -> HOLD wins", h["overall"] == "HOLD" and h["offices"]["registrar"]["status"] == "HOLD")
check("manual hold appears in outstanding", any(o["type"] == "manual_hold" and o["detail"] == "Missing TOR" for o in h["outstanding"]))
with c:
    db.release_hold(c, hold_id, staff_id)
check("releasing the hold returns to PENDING", clearance.compute_overall(c, "2026-29417")["overall"] == "PENDING")

with real_conn:
    staff2 = db.create_user(real_conn, "staff2", "fakehash", "staff")
    db.add_hold(real_conn, "2026-29417", "accounting", "Clearance fee unpaid", staff2)
check("manual hold turns a CLEARED student into HOLD", clearance.compute_overall(real_conn, "2026-29417")["overall"] == "HOLD")
with real_conn:
    db.add_hold(real_conn, "2025-81367", "registrar", "Pending form", staff2)
loa2 = clearance.compute_overall(real_conn, "2025-81367")
check("manual hold on the LOA student: still NOT_APPLICABLE_LOA, hold listed",
      loa2["overall"] == "NOT_APPLICABLE_LOA" and any(o["type"] == "manual_hold" for o in loa2["outstanding"]))

print("\nALL CHECKS PASSED")