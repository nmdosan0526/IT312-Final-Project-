"""Import writer (R1, R9, R14): verify, parse, save, claim the nonce, all or nothing.

Flow for import_file():
  1. security.verify_manifest   keys, filename, HMAC, raw SHA-256, source, nonce (read-only)
  2. load the masterlist        an empty masterlist stops the import (nothing is written)
  3. parse the VERIFIED bytes   library XML or accounting CSV
  4. security.check_record_count
  5. ONE transaction: import run + clearance rows + reject log + finish run + claim nonce

Expected failures return a dict with status REJECTED_FILE (or ERROR) and are logged in
import_runs. The nonce is NOT consumed. Unexpected exceptions (bugs, crashes) propagate;
their transaction is rolled back, so the nonce stays unused and the import can be retried.
"""
from pathlib import Path

from hub import db, security
from importers.accounting_importer import parse_accounting
from importers.common import FileRejected, load_masterlist
from importers.library_importer import parse_library

PARSERS = {"library": parse_library, "accounting": parse_accounting}


def _clean(text, limit):
    """Printable, single-line, length-limited text for logs (file names can come from attackers)."""
    text = "" if text is None else str(text)
    text = "".join(ch if ch.isprintable() else "?" for ch in text)
    return text[:limit]


def _result(status, source, file_name, run_id, code=None, message=None,
            total=0, accepted=0, rejected=0, warnings=None):
    return {"status": status, "source": source, "file": file_name, "run_id": run_id,
            "code": code, "message": message, "total": total, "accepted": accepted,
            "rejected": rejected, "warnings": warnings or []}


def _log_failed_run(conn, source, file_name, status, code, message):
    """Record a failed import in its own small transaction. Returns the run id."""
    with conn:
        run_id = db.start_import_run(conn, source, file_name)
        db.finish_import_run(conn, run_id, status, 0, 0, 0, _clean(f"{code}: {message}", 300))
    return run_id


def import_file(conn, data_path, expected_source, key=None):
    """Import one drop-folder file. `key` is for tests; normally the key comes from HUB_HMAC_KEY."""
    if expected_source not in PARSERS:
        raise ValueError(f"expected_source must be one of {sorted(PARSERS)}")
    data_path = Path(data_path)
    file_name = _clean(data_path.name, 200)

    def failed(status, code, message):
        run_id = _log_failed_run(conn, expected_source, file_name, status, code, message)
        return _result(status, expected_source, file_name, run_id, code=code, message=_clean(message, 300))

    # 1. manifest checks (reads the data file once)
    try:
        manifest, data = security.verify_manifest(conn, data_path, key=key, expected_source=expected_source)
    except security.ManifestError as exc:
        return failed("REJECTED_FILE", exc.code, exc.message)

    # 2. masterlist must exist
    masterlist = load_masterlist(conn)
    if not masterlist:
        return failed("ERROR", "NO_MASTERLIST",
                      "the students table is empty; run: python -m hub.registrar_sync")

    # 3 and 4. parse the verified bytes, then compare with the signed record count
    try:
        parsed = PARSERS[expected_source](data, file_name, masterlist)
        security.check_record_count(manifest, parsed.total)
    except FileRejected as exc:
        return failed("REJECTED_FILE", exc.code, exc.message)
    except security.ManifestError as exc:
        return failed("REJECTED_FILE", exc.code, exc.message)

    # 5. everything is saved together, or nothing is
    try:
        with conn:
            run_id = db.start_import_run(conn, expected_source, file_name)
            for rec in parsed.accepted:
                db.upsert_clearance(
                    conn, rec["student_id"], rec["office"], rec["status"],
                    unreturned_books=rec["unreturned_books"], amount_centavos=rec["amount_centavos"],
                    last_date=rec["last_date"], reason=rec["reason"], source_file=rec["source_file"])
            for rej in parsed.rejected:
                db.add_reject(conn, run_id, expected_source, rej["record_ref"], rej["reasons"], rej["raw_record"])
            db.finish_import_run(conn, run_id, "SUCCESS", parsed.total, len(parsed.accepted),
                                 len(parsed.rejected), f"{len(parsed.warnings)} warning(s)")
            security.claim_nonce(conn, manifest)   # raises REPLAY if another import won the race
    except security.ManifestError as exc:           # the with-block already rolled everything back
        return failed("REJECTED_FILE", exc.code, exc.message)

    return _result("SUCCESS", expected_source, file_name, run_id, total=parsed.total,
                   accepted=len(parsed.accepted), rejected=len(parsed.rejected),
                   warnings=parsed.warnings)