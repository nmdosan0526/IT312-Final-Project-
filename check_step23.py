"""Throwaway sanity check for Step 2.3 (manifest verification). In-memory database only."""
import json
import os
import shutil
import tempfile
from pathlib import Path

os.environ.setdefault("HUB_SECRET_KEY", "test-only-secret-key")

from hub import db, security  # noqa: E402
from hub.security import ManifestError  # noqa: E402

ROOT = Path(__file__).resolve().parent
TEST_KEY = b"test-only-manifest-key"


def check(label, condition):
    print(("PASS  " if condition else "FAIL  ") + label)
    if not condition:
        raise SystemExit(1)


def expect_code(label, code, fn):
    try:
        fn()
    except ManifestError as exc:
        check(f"{label} -> {exc.code}", exc.code == code)
    else:
        check(f"{label} (should have been rejected as {code})", False)


# ------------------------------------------------------------------
print("=== Part A: real starter files, real HUB_HMAC_KEY ===")
try:
    security.hmac_key()
except RuntimeError as exc:
    print("STOP:", exc)
    raise SystemExit(1)

conn = db.connect(":memory:")
db.init_db(conn)

acc_path = ROOT / "drop_folder" / "accounting_balances_2026-11-20.csv"
lib_path = ROOT / "drop_folder" / "library_export_2026-11-20.xml"
tam_path = ROOT / "tamper_tests" / "accounting_balances_2026-11-20.csv"

manifest, data = security.verify_manifest(conn, acc_path, expected_source="accounting")
check("accounting CSV verifies (42 records)", manifest["record_count"] == 42 and len(data) == acc_path.stat().st_size)
manifest_lib, data_lib = security.verify_manifest(conn, lib_path, expected_source="library")
check("library XML verifies (29 records)", manifest_lib["record_count"] == 29)

check("verify alone does not consume the nonce", not db.is_nonce_used(conn, manifest["nonce"]))
security.verify_manifest(conn, acc_path)
check("verifying twice before an import is still fine", True)

expect_code("wrong expected source", "SOURCE_MISMATCH",
            lambda: security.verify_manifest(conn, acc_path, expected_source="library"))

expect_code("tamper_tests file (balance changed after signing)", "HASH_MISMATCH",
            lambda: security.verify_manifest(conn, tam_path))
tam_manifest = security.load_manifest(security.manifest_path_for(tam_path))
check("rejected tamper file did NOT consume its nonce", not db.is_nonce_used(conn, tam_manifest["nonce"]))

with conn:
    security.claim_nonce(conn, manifest)  # pretend the import succeeded
expect_code("same accounting file again (replay)", "REPLAY",
            lambda: security.verify_manifest(conn, acc_path))
try:
    with conn:
        security.claim_nonce(conn, manifest)
    check("claiming a used nonce raises", False)
except ManifestError as exc:
    check("claiming a used nonce raises REPLAY", exc.code == "REPLAY")

check("record count matches", security.check_record_count(manifest, 42) is None)
expect_code("wrong record count after parsing", "COUNT_MISMATCH",
            lambda: security.check_record_count(manifest, 41))

# ------------------------------------------------------------------
print("\n=== Part B: forged and tampered files in a temp folder (test-only key) ===")


def write_signed(folder, name, content, source="accounting", nonce="a1" * 16, count=3, key=TEST_KEY):
    """Create <name> and <name>.manifest.json, correctly signed with `key`."""
    (folder / name).write_bytes(content)
    manifest = {
        "file": name, "source": source, "sha256": security.sha256_hex(content),
        "record_count": count, "created_at": "2026-11-20T22:00:00+08:00", "nonce": nonce,
    }
    manifest["signature"] = security.compute_signature(manifest, key)
    manifest_file = folder / (name + security.MANIFEST_SUFFIX)
    manifest_file.write_text(json.dumps(manifest), encoding="utf-8")
    return manifest_file


def rewrite_manifest(manifest_file, **changes):
    m = json.loads(manifest_file.read_text(encoding="utf-8"))
    m.update(changes)
    manifest_file.write_text(json.dumps(m), encoding="utf-8")


db2 = db.connect(":memory:")
db.init_db(db2)
CONTENT = b"StudentNo,Name\r\n2023-59928,Morales\r\n2024-46072,Santos\r\n"

with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)

    mf = write_signed(tmp, "good.csv", CONTENT)
    m, d = security.verify_manifest(db2, tmp / "good.csv", key=TEST_KEY)
    check("good signed file passes", d == CONTENT and m["source"] == "accounting")

    # Tampered manifest: the signature no longer matches
    mf = write_signed(tmp, "t1.csv", CONTENT)
    rewrite_manifest(mf, record_count=999)
    expect_code("manifest record_count edited", "BAD_SIGNATURE",
                lambda: security.verify_manifest(db2, tmp / "t1.csv", key=TEST_KEY))

    mf = write_signed(tmp, "t2.csv", CONTENT)
    rewrite_manifest(mf, nonce="ff" * 16)
    expect_code("nonce edited to dodge replay check", "BAD_SIGNATURE",
                lambda: security.verify_manifest(db2, tmp / "t2.csv", key=TEST_KEY))

    # Tampered file: hash no longer matches
    write_signed(tmp, "t3.csv", CONTENT)
    (tmp / "t3.csv").write_bytes(CONTENT + b"2099-00000,Hacker\r\n")
    expect_code("file changed after signing", "HASH_MISMATCH",
                lambda: security.verify_manifest(db2, tmp / "t3.csv", key=TEST_KEY))

    # Line endings count: CRLF signed, LF delivered
    write_signed(tmp, "t4.csv", CONTENT)
    (tmp / "t4.csv").write_bytes(CONTENT.replace(b"\r\n", b"\n"))
    expect_code("CRLF file saved as LF", "HASH_MISMATCH",
                lambda: security.verify_manifest(db2, tmp / "t4.csv", key=TEST_KEY))

    # Attacker changes the file AND updates sha256 in the manifest, but has no key
    mf = write_signed(tmp, "t5.csv", CONTENT)
    evil = CONTENT + b"2099-00000,Hacker\r\n"
    (tmp / "t5.csv").write_bytes(evil)
    rewrite_manifest(mf, sha256=security.sha256_hex(evil))
    expect_code("file AND sha256 edited, no key to re-sign", "BAD_SIGNATURE",
                lambda: security.verify_manifest(db2, tmp / "t5.csv", key=TEST_KEY))

    # Manifest signed with a different key
    write_signed(tmp, "t6.csv", CONTENT, key=b"attacker-key")
    expect_code("manifest signed with the wrong key", "BAD_SIGNATURE",
                lambda: security.verify_manifest(db2, tmp / "t6.csv", key=TEST_KEY))

    # A valid pair copied under a new name
    write_signed(tmp, "orig.csv", CONTENT)
    shutil.copyfile(tmp / "orig.csv", tmp / "renamed.csv")
    shutil.copyfile(tmp / "orig.csv.manifest.json", tmp / "renamed.csv.manifest.json")
    expect_code("valid pair renamed (file field mismatch)", "FILENAME_MISMATCH",
                lambda: security.verify_manifest(db2, tmp / "renamed.csv", key=TEST_KEY))

    # Structure problems
    mf = write_signed(tmp, "t7.csv", CONTENT)
    m = json.loads(mf.read_text(encoding="utf-8"))
    del m["nonce"]
    mf.write_text(json.dumps(m), encoding="utf-8")
    expect_code("manifest without nonce", "MANIFEST_KEYS",
                lambda: security.verify_manifest(db2, tmp / "t7.csv", key=TEST_KEY))

    mf = write_signed(tmp, "t8.csv", CONTENT)
    rewrite_manifest(mf, extra="surprise")
    expect_code("manifest with an unknown key", "MANIFEST_KEYS",
                lambda: security.verify_manifest(db2, tmp / "t8.csv", key=TEST_KEY))

    mf = write_signed(tmp, "t9.csv", CONTENT)
    rewrite_manifest(mf, record_count=True)
    expect_code("record_count is a boolean", "MANIFEST_KEYS",
                lambda: security.verify_manifest(db2, tmp / "t9.csv", key=TEST_KEY))

    mf = write_signed(tmp, "t10.csv", CONTENT, source="payroll")
    expect_code("source not in allow-list", "MANIFEST_KEYS",
                lambda: security.verify_manifest(db2, tmp / "t10.csv", key=TEST_KEY))

    mf = write_signed(tmp, "t11.csv", CONTENT)
    mf.write_text("{ this is not json", encoding="utf-8")
    expect_code("manifest is not JSON", "MANIFEST_BAD_JSON",
                lambda: security.verify_manifest(db2, tmp / "t11.csv", key=TEST_KEY))

    (tmp / "t12.csv").write_bytes(CONTENT)
    expect_code("data file without a manifest", "MANIFEST_MISSING",
                lambda: security.verify_manifest(db2, tmp / "t12.csv", key=TEST_KEY))

    write_signed(tmp, "t13.csv", CONTENT)
    (tmp / "t13.csv").unlink()
    expect_code("manifest without its data file", "DATA_MISSING",
                lambda: security.verify_manifest(db2, tmp / "t13.csv", key=TEST_KEY))

    # Replay with a synthetic file
    write_signed(tmp, "t14.csv", CONTENT, nonce="c3" * 16)
    m, d = security.verify_manifest(db2, tmp / "t14.csv", key=TEST_KEY)
    with db2:
        security.claim_nonce(db2, m)
    expect_code("synthetic file replayed", "REPLAY",
                lambda: security.verify_manifest(db2, tmp / "t14.csv", key=TEST_KEY))

# ------------------------------------------------------------------
print("\n=== Part C: key handling ===")
saved = os.environ.get("HUB_HMAC_KEY")
try:
    os.environ["HUB_HMAC_KEY"] = "change-me-hmac-key"
    try:
        security.hmac_key()
        check("placeholder HUB_HMAC_KEY is refused", False)
    except RuntimeError:
        check("placeholder HUB_HMAC_KEY is refused", True)
    os.environ["HUB_HMAC_KEY"] = ""
    try:
        security.hmac_key()
        check("empty HUB_HMAC_KEY is refused", False)
    except RuntimeError:
        check("empty HUB_HMAC_KEY is refused", True)
finally:
    if saved is None:
        os.environ.pop("HUB_HMAC_KEY", None)
    else:
        os.environ["HUB_HMAC_KEY"] = saved

print("\nALL CHECKS PASSED")