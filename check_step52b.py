"""Throwaway check for Step 5.2b: automate_imports.py shares csv_safe / masked_raw with hub/reports.py."""
import csv
import os
import shutil
import sys
import tempfile
from pathlib import Path

import automate_imports
from hub import db, reports

failures = 0


def check(name, condition):
    global failures
    print(("PASS  " if condition else "FAIL  ") + name)
    if not condition:
        failures += 1


check("automate_imports.csv_safe is the function from hub/reports.py",
      automate_imports.csv_safe is reports.csv_safe)
check("automate_imports.masked_raw is the function from hub/reports.py",
      automate_imports.masked_raw is reports.masked_raw)

source_text = Path(automate_imports.__file__).read_text(encoding="utf-8")
check("no second definition of csv_safe in automate_imports.py", "def csv_safe" not in source_text)
check("no second definition of masked_raw in automate_imports.py", "def masked_raw" not in source_text)

tmp = tempfile.mkdtemp(prefix="hub52b_")
try:
    conn = db.connect(os.path.join(tmp, "test.db"))
    db.init_db(conn)
    with conn:
        run_id = db.start_import_run(conn, "library", "library_export_2026-11-01.xml")
        db.finish_import_run(conn, run_id, "SUCCESS", 2, 0, 1)
        db.add_reject(conn, run_id, "library", "row 3", ["=1+1", "bad date for 2025-00002"],
                      {"studentNo": "2025-00001", "Name": "Test"})
        empty_run = db.start_import_run(conn, "library", "library_export_2026-11-02.xml")
        db.finish_import_run(conn, empty_run, "SUCCESS", 1, 1, 0)

    logs = Path(tmp)
    path = automate_imports.write_reject_report(
        conn, [(run_id, "library", "library_export_2026-11-01.xml")], logs, "teststamp")
    check("report file is named rejects_<stamp>.csv", path is not None and path.name == "rejects_teststamp.csv")
    table = list(csv.reader(open(path, newline="", encoding="utf-8")))
    check("report has a header and exactly one data row", len(table) == 2 and len(table[0]) == 6)
    row = table[1]
    check("reasons: formula gets a leading apostrophe and the ID inside is masked",
          row[4] == "'=1+1 | bad date for 2025-***02")
    check("raw record: student number masked, other fields kept",
          "2025-***01" in row[5] and "2025-00001" not in row[5] and '"Name": "Test"' in row[5])
    check("a run without rejects writes no report",
          automate_imports.write_reject_report(conn, [(empty_run, "library", "x.xml")], logs, "none") is None)
    conn.close()
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print()
print("All checks passed." if failures == 0 else f"{failures} check(s) FAILED.")
sys.exit(1 if failures else 0)