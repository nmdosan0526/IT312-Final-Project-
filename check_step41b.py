"""Throwaway sanity check for Step 4.1b (mapping adapters). No database, no network.

Part A uses your real drop_folder files, verified with the real HUB_HMAC_KEY from .env.
Parts B and C use synthetic inputs.
"""
import json
import os
import re
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("HUB_SECRET_KEY", "test-only-secret-key")

from hub import db, security  # noqa: E402
from importers import common  # noqa: E402
from importers.accounting_importer import parse_accounting  # noqa: E402
from importers.common import FileRejected  # noqa: E402
from importers.library_importer import NAME_RE, parse_library  # noqa: E402

ROOT = Path(__file__).resolve().parent


def check(label, condition):
    print(("PASS  " if condition else "FAIL  ") + label)
    if not condition:
        raise SystemExit(1)


def expect_rejected(label, code, fn):
    try:
        fn()
    except FileRejected as exc:
        check(f"{label} -> {exc.code}", exc.code == code)
    else:
        check(f"{label} (expected FileRejected {code})", False)


def has(reasons, text):
    return any(text in r for r in reasons)


raw_students = json.loads((ROOT / "registrar_students.json").read_text(encoding="utf-8"))["students"]
MASTER = {s["student_id"]: {k: s[k] for k in ("last_name", "first_name", "program_code", "year_level", "status")}
          for s in raw_students}
check("masterlist has 40 students", len(MASTER) == 40)

# ------------------------------------------------------------------
print("\n=== Part A: real starter files (manifest verified first) ===")
try:
    security.hmac_key()
except RuntimeError as exc:
    print("STOP:", exc)
    raise SystemExit(1)

conn = db.connect(":memory:")
db.init_db(conn)
lib_path = ROOT / "drop_folder" / "library_export_2026-11-20.xml"
acc_path = ROOT / "drop_folder" / "accounting_balances_2026-11-20.csv"
lib_manifest, lib_bytes = security.verify_manifest(conn, lib_path, expected_source="library")
acc_manifest, acc_bytes = security.verify_manifest(conn, acc_path, expected_source="accounting")

lib = parse_library(lib_bytes, lib_path.name, MASTER)
print("INFO ", lib.summary())
check("library: 29 records parsed and the signed record_count matches",
      lib.total == 29 and security.check_record_count(lib_manifest, lib.total) is None)
check("library: 25 accepted, 4 rejected", len(lib.accepted) == 25 and len(lib.rejected) == 4)
by_ref = {r["record_ref"]: r for r in lib.rejected}
check("library: rejected cards are LIB-0026 to LIB-0029", sorted(by_ref) == ["LIB-0026", "LIB-0027", "LIB-0028", "LIB-0029"])
r = by_ref["LIB-0026"]["reasons"]
check("LIB-0026: name format + not in masterlist (2 reasons)",
      len(r) == 2 and has(r, "LAST, First M.") and has(r, "masterlist"))
r = by_ref["LIB-0027"]["reasons"]
check("LIB-0027: student number format + not in masterlist (2 reasons)",
      len(r) == 2 and has(r, "NNNN-NNNNN") and has(r, "masterlist"))
r = by_ref["LIB-0028"]["reasons"]
check("LIB-0028: BSHM + invalid date + not in masterlist (3 reasons)",
      len(r) == 3 and has(r, "BSHM") and has(r, "31/09/2026") and has(r, "masterlist"))
r = by_ref["LIB-0029"]["reasons"]
check("LIB-0029: negative fine + duplicate (2 reasons)",
      len(r) == 2 and has(r, "negative fine -5.00") and has(r, "duplicate"))
accepted_ids = [a["student_id"] for a in lib.accepted]
check("LIB-0001 (first 2023-59928) was kept", "2023-59928" in accepted_ids and accepted_ids.count("2023-59928") == 1)
check("library: 15 HOLD and 10 CLEARED", sum(a["status"] == "HOLD" for a in lib.accepted) == 15
      and sum(a["status"] == "CLEARED" for a in lib.accepted) == 10)
loa_rec = next(a for a in lib.accepted if a["student_id"] == "2025-81367")
check("LOA student's library row: HOLD, 1 book, 4050 centavos, date 2026-09-09",
      loa_rec["status"] == "HOLD" and loa_rec["unreturned_books"] == 1
      and loa_rec["amount_centavos"] == 4050 and loa_rec["last_date"] == "2026-09-09")
check("a library record has the full common-schema keys", set(loa_rec) == {
    "student_id", "office", "status", "unreturned_books", "amount_centavos", "last_date",
    "reason", "source_file", "record_ref"})
for w in lib.warnings:
    print("INFO  library warning:", w["record_ref"], w["message"])

acc = parse_accounting(acc_bytes, acc_path.name, MASTER)
print("INFO ", acc.summary())
check("accounting: 42 rows parsed and the signed record_count matches",
      acc.total == 42 and security.check_record_count(acc_manifest, acc.total) is None)
check("accounting: 40 accepted, 2 rejected", len(acc.accepted) == 40 and len(acc.rejected) == 2)
by_ref = {r["record_ref"]: r for r in acc.rejected}
check("accounting: rejected rows are row 41 and row 42", sorted(by_ref) == ["row 41", "row 42"])
r = by_ref["row 41"]["reasons"]
check("Ghost, Student: only 'not in masterlist'", len(r) == 1 and has(r, "masterlist"))
r = by_ref["row 42"]["reasons"]
check("corrupted row: Paid, Balance, date, name, duplicate (5 reasons)",
      len(r) == 5 and has(r, "Paid not numeric") and has(r, "Balance not numeric")
      and has(r, "invalid date '2026-13-01'") and has(r, "name does not match") and has(r, "duplicate"))
check("the valid earlier 2024-45481 row was kept",
      [a["student_id"] for a in acc.accepted].count("2024-45481") == 1)
check("accounting: 21 HOLD and 19 CLEARED", sum(a["status"] == "HOLD" for a in acc.accepted) == 21
      and sum(a["status"] == "CLEARED" for a in acc.accepted) == 19)
row = next(a for a in acc.accepted if a["student_id"] == "2024-46072")
check("2024-46072: HOLD, 150000 centavos, date 2026-10-27",
      row["status"] == "HOLD" and row["amount_centavos"] == 150000 and row["last_date"] == "2026-10-27")
row = next(a for a in acc.accepted if a["student_id"] == "2025-93355")
check("2025-93355: empty payment date becomes None, 1045050 centavos",
      row["last_date"] is None and row["amount_centavos"] == 1045050)
row = next(a for a in acc.accepted if a["student_id"] == "2023-38239")
check("2023-38239: 3,200.25 becomes 320025 centavos (no float error)", row["amount_centavos"] == 320025)
for w in acc.warnings:
    print("INFO  accounting warning:", w["record_ref"], w["message"])

print("\nINFO  reject logs as an export would show them (IDs masked, R16):")
for res in (lib, acc):
    for rej in res.rejected:
        line = security.mask_ids_in_text(json.dumps(rej, ensure_ascii=False))
        print("     ", line[:150])
        raw_ids = re.findall(r"[0-9]{4}-[0-9]{5}", json.dumps(rej["raw_record"]))
        check(f"{rej['record_ref']}: masking removes every full ID", all(i not in line for i in raw_ids))

tam = ROOT / "tamper_tests" / "accounting_balances_2026-11-20.csv"
try:
    security.verify_manifest(conn, tam)
    check("tamper file must be refused before parsing", False)
except security.ManifestError as exc:
    check("tamper file is refused by verify_manifest, so the parser is never reached", exc.code == "HASH_MISMATCH")

# ------------------------------------------------------------------
print("\n=== Part B: helper functions ===")
check("parse_money '1,500.00'", common.parse_money("1,500.00") == Decimal("1500.00"))
check("parse_money ' 9,200.00 '", common.parse_money(" 9,200.00 ") == Decimal("9200.00"))
check("parse_money '0.00'", common.parse_money("0.00") == Decimal("0.00"))
check("parse_money '-5.00' is negative", common.parse_money("-5.00") < 0)
for bad in ("abc", "x", "NaN", "Infinity", "1e3", "1,5,00", "1.234", "", "1,500.", "--5", None, 12):
    try:
        common.parse_money(bad)
        check(f"parse_money {bad!r} must fail", False)
    except ValueError:
        check(f"parse_money {bad!r} refused", True)
check("to_centavos 40.50 -> 4050", common.to_centavos(Decimal("40.50")) == 4050)
check("to_centavos 10,450.50 -> 1045050", common.to_centavos(common.parse_money("10,450.50")) == 1045050)
check("0.10 + 0.20 in Decimal is exactly 0.30 (float is not)", Decimal("0.10") + Decimal("0.20") == Decimal("0.30")
      and 0.1 + 0.2 != 0.3)
check("us date 10/27/2026 -> 2026-10-27", common.parse_us_date("10/27/2026") == "2026-10-27")
for bad in ("31/09/2026", "02/30/2026", "2026-10-27", "10/27/26", "10/27/2026\n", "", None):
    try:
        common.parse_us_date(bad)
        check(f"us date {bad!r} must fail", False)
    except ValueError:
        check(f"us date {bad!r} refused", True)
for bad in ("2026-13-01", "2026-02-30", "26-11-27", "2026-11-27\n", "11/27/2026"):
    try:
        common.parse_iso_date(bad)
        check(f"iso date {bad!r} must fail", False)
    except ValueError:
        check(f"iso date {bad!r} refused", True)
check("iso date valid", common.parse_iso_date("2026-11-20") == "2026-11-20")
for good in ("MORALES, Rhea B.", "DELA CRUZ, Ramil M.", "TORRES, John Lloyd M.", "CRUZ, Ella M."):
    check(f"name format accepted: {good}", NAME_RE.fullmatch(good) is not None)
for bad in ("PASCUAL Ramil", "Morales, Rhea B.", "", "MORALES,Rhea", "MORALES, rhea B."):
    check(f"name format refused: {bad!r}", NAME_RE.fullmatch(bad) is None)

# ------------------------------------------------------------------
print("\n=== Part C: synthetic library and accounting inputs ===")


def borrower(card="LIB-0001", name="MORALES, Rhea B.", sn="2023-59928", prog="BSA", yr="4",
             date="10/27/2026", books="0", fines="0.00", skip=None, extra=""):
    fields = {"name": name, "studentNo": sn, "program": prog, "yearLevel": yr, "email": "x@dnsc.edu.ph",
              "lastBorrowed": date, "unreturnedBooks": books, "unpaidFines": fines}
    inner = "".join(f"<{k}>{v}</{k}>" for k, v in fields.items() if k != skip)
    return f'<borrower card="{card}">{inner}{extra}</borrower>'


def xml_bytes(*items):
    return ('<?xml version="1.0" encoding="UTF-8"?><borrowers exported="2026-11-20" branch="X">'
            + "".join(items) + "</borrowers>").encode("utf-8")


def lib_parse(*items):
    return parse_library(xml_bytes(*items), "t.xml", MASTER)


res = lib_parse(borrower("LIB-0001"), borrower("LIB-0002"))
check("same student twice: first kept, second rejected as duplicate",
      len(res.accepted) == 1 and len(res.rejected) == 1 and has(res.rejected[0]["reasons"], "duplicate"))
for bad_fine in ("NaN", "Infinity", "1e3", "10.505", "abc", ""):
    res = lib_parse(borrower(fines=bad_fine))
    check(f"fine {bad_fine!r} rejected", len(res.rejected) == 1 and has(res.rejected[0]["reasons"], "fine not a valid amount"))
res = lib_parse(borrower(prog="BSIT"))
check("program differs from Registrar: accepted with a warning", len(res.accepted) == 1 and len(res.warnings) == 1)
res = lib_parse(borrower(skip="email"))
check("missing <email> element rejects the record", len(res.rejected) == 1 and has(res.rejected[0]["reasons"], "missing email"))
res = lib_parse(borrower(extra="<phone>123</phone>"))
check("extra element rejects the record", len(res.rejected) == 1 and has(res.rejected[0]["reasons"], "unexpected phone"))
res = lib_parse(borrower(date="02/30/2026"))
check("02/30/2026 rejected", has(res.rejected[0]["reasons"], "invalid date"))
res = lib_parse(borrower(date="2026-10-27"))
check("ISO date in the MM/DD/YYYY field rejected", has(res.rejected[0]["reasons"], "invalid date"))
res = lib_parse(borrower(name="Morales, Rhea B."))
check("lowercase surname rejected", has(res.rejected[0]["reasons"], "LAST, First M."))
res = lib_parse(borrower(yr="9"), borrower("LIB-0002", sn="2024-46072", name="SANTOS, Rhea D.", prog="BSED-MATH", yr="3", books="x"))
check("bad year level and bad book count rejected",
      has(res.rejected[0]["reasons"], "year level") and has(res.rejected[1]["reasons"], "unreturned books"))
res = lib_parse(borrower("BAD-1"))
check("malformed card rejected, reference falls back to 'record N'",
      res.rejected[0]["record_ref"] == "record 1" and has(res.rejected[0]["reasons"], "card"))
res = lib_parse(borrower(books="2", fines="0.00"))
check("2 unreturned books, no fines -> HOLD", res.accepted[0]["status"] == "HOLD")
res = lib_parse(borrower(books="0", fines="0.01"))
check("fines of 0.01 -> HOLD (Decimal, no rounding away)", res.accepted[0]["status"] == "HOLD" and res.accepted[0]["amount_centavos"] == 1)
res = lib_parse()
check("empty <borrowers> gives 0 records", res.total == 0)

xxe = (b'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
       b'<borrowers><borrower card="LIB-0001">&x;</borrower></borrowers>')
expect_rejected("XXE external entity", "XML_FORBIDDEN", lambda: parse_library(xxe, "t.xml", MASTER))
laughs = (b'<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "lol"><!ENTITY b "&a;&a;&a;&a;">]>'
          b'<borrowers>&b;</borrowers>')
expect_rejected("entity expansion ('billion laughs' style)", "XML_FORBIDDEN", lambda: parse_library(laughs, "t.xml", MASTER))
expect_rejected("not XML at all", "XML_BAD", lambda: parse_library(b"hello", "t.xml", MASTER))
expect_rejected("truncated XML", "XML_BAD", lambda: parse_library(xml_bytes(borrower())[:-20], "t.xml", MASTER))
expect_rejected("wrong root element", "XML_BAD_ROOT", lambda: parse_library(b"<students></students>", "t.xml", MASTER))
expect_rejected("unexpected child of the root", "XML_BAD_STRUCTURE",
                lambda: parse_library(b"<borrowers><hacker/></borrowers>", "t.xml", MASTER))

HEADER = "StudentNo,Name,Term,Assessed,Paid,Balance,LastPaymentDate"


def csv_bytes(*lines, bom=False, header=HEADER):
    body = "\r\n".join([header, *lines]) + "\r\n"
    return (("\ufeff" if bom else "") + body).encode("utf-8")


def acc_parse(*lines, **kw):
    return parse_accounting(csv_bytes(*lines, **kw), "t.csv", MASTER)


T = "1S 2026-2027"
res = acc_parse(f'2023-59928,"Morales, Rhea",{T},"1,000.00","1,500.00",-500.00,2026-09-16')
check("negative balance accepted as CLEARED with an overpayment warning",
      len(res.accepted) == 1 and res.accepted[0]["status"] == "CLEARED"
      and res.accepted[0]["amount_centavos"] == -50000 and has([w["message"] for w in res.warnings], "overpayment"))
res = acc_parse(f'2024-46072,"Santos, Rhea",{T},"9,200.00","7,700.00","1,000.00",2026-10-27')
check("Assessed - Paid != Balance: accepted, warning, signed Balance used",
      res.accepted[0]["amount_centavos"] == 100000 and has([w["message"] for w in res.warnings], "Assessed - Paid"))
res = acc_parse(f'2023-59928,"  MORALES,  rhea ",{T},"1,500.00",0.00,"1,500.00",')
check("name match ignores case and extra spaces; empty date allowed", len(res.accepted) == 1 and res.accepted[0]["last_date"] is None)
res = acc_parse(f'2023-59928,"Morales, Rhea",Term X,"1,500.00",0.00,"1,500.00",')
check("bad term rejected", has(res.rejected[0]["reasons"], "term invalid"))
res = acc_parse(f'2023-59928,"Morales, Rhea",{T}')
check("wrong column count rejected", has(res.rejected[0]["reasons"], "expected 7 columns"))
res = acc_parse(f'2023-59928,"Morales, Rhea",{T},"-1.00",0.00,0.00,')
check("negative Assessed rejected", has(res.rejected[0]["reasons"], "Assessed is negative"))
res = acc_parse(f'2023-59928,"Morales, Rhea",{T},"1,000.00",0.00,"1,000.00",', f'2023-59928,"Morales, Rhea",{T},"2,000.00",0.00,"2,000.00",')
check("second row for the same student rejected, first kept",
      len(res.accepted) == 1 and res.accepted[0]["amount_centavos"] == 100000 and has(res.rejected[0]["reasons"], "duplicate"))
res = acc_parse(f'2023-1234,"Morales, Rhea",{T},0.00,0.00,0.00,')
check("malformed ID: format + not in masterlist", has(res.rejected[0]["reasons"], "NNNN-NNNNN") and has(res.rejected[0]["reasons"], "masterlist"))
res = acc_parse(f'2023-59928,"",{T},0.00,0.00,0.00,')
check("empty name rejected", has(res.rejected[0]["reasons"], "name missing"))
res = acc_parse(f'2023-59928,"Morales, Rhea",{T},0.00,0.00,0.00,', "", "", bom=True)
check("BOM tolerated and blank lines skipped", res.total == 1 and len(res.accepted) == 1)
expect_rejected("wrong CSV header", "CSV_BAD_HEADER", lambda: acc_parse(header="StudentNo,Name"))
expect_rejected("empty file", "CSV_BAD_HEADER", lambda: parse_accounting(b"", "t.csv", MASTER))
expect_rejected("non-UTF-8 bytes", "CSV_BAD_ENCODING", lambda: parse_accounting(b"\xff\xfe\x00bad", "t.csv", MASTER))

print("\nALL CHECKS PASSED")