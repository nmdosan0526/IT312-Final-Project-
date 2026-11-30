"""Security layer for the DNSC e-Clearance Hub (R11, R12, R14, R16).

Contents:
  * PBKDF2-HMAC-SHA256 password hashing with a random salt (R12)
  * login, token issue, token check, token revoke (R12)
  * role checks: 401 for no/invalid token, 403 for wrong role (R12)
  * student ID validation (R11) and masking (R16)
  * manifest verification: HMAC-SHA256 + SHA-256 + anti-replay nonce (R14)

Rules this file follows:
  * Passwords and raw tokens are never logged, printed, or stored.
  * Raw tokens are stored only as HMAC-SHA256(HUB_SECRET_KEY, token).
  * Secrets come from environment variables (.env), never from code.
"""
import functools
import hashlib
import hmac
import json
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from hub import db  # importing db also loads .env

SCHEME = "pbkdf2_sha256"
PBKDF2_ITERATIONS = 600_000
SALT_BYTES = 16
HASH_BYTES = 32

DEFAULT_TOKEN_TTL_MINUTES = 60
MAX_TOKEN_LENGTH = 200

# [0-9] instead of \d: \d also matches non-ASCII digits in Python 3.
STUDENT_ID_RE = re.compile(r"[0-9]{4}-[0-9]{5}")
USERNAME_RE = re.compile(r"[A-Za-z0-9_.-]{3,32}")
_ID_IN_TEXT_RE = re.compile(r"(?<![0-9])[0-9]{4}-[0-9]{5}(?![0-9])")

MIN_PASSWORD_LENGTH = 10


# ------------------------------------------------------------ validation

def is_valid_student_id(value):
    """Allow-list check for student IDs (R11). fullmatch means no trailing junk or newline."""
    return isinstance(value, str) and STUDENT_ID_RE.fullmatch(value) is not None


def validate_username(username):
    """Return a list of problems (empty list means OK)."""
    if not isinstance(username, str) or USERNAME_RE.fullmatch(username) is None:
        return ["username must be 3-32 characters: letters, digits, underscore, dot, or dash"]
    return []


def validate_password(password):
    """Return a list of problems (empty list means OK)."""
    problems = []
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH:
        problems.append(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
    return problems


# ------------------------------------------------------ password hashing

def hash_password(password, iterations=PBKDF2_ITERATIONS):
    """Return 'pbkdf2_sha256$iterations$salt_hex$hash_hex' using a fresh random salt."""
    if not isinstance(password, str) or password == "":
        raise ValueError("password must be a non-empty string")
    salt = secrets.token_bytes(SALT_BYTES)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations, dklen=HASH_BYTES)
    return f"{SCHEME}${iterations}${salt.hex()}${digest.hex()}"


def verify_password(password, stored):
    """True only if `password` matches the stored hash. Never raises on bad input."""
    if not isinstance(password, str) or not isinstance(stored, str):
        return False
    try:
        scheme, iterations_text, salt_hex, hash_hex = stored.split("$")
        if scheme != SCHEME:
            return False
        iterations = int(iterations_text)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
    except ValueError:
        return False
    if iterations < 1 or len(salt) == 0 or len(expected) != HASH_BYTES:
        return False
    derived = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations, dklen=HASH_BYTES)
    return hmac.compare_digest(derived, expected)


@functools.lru_cache(maxsize=1)
def _dummy_hash():
    """A real hash of a random password, used so unknown usernames cost the same time as known ones."""
    return hash_password(secrets.token_urlsafe(16))


# ------------------------------------------------------------------ login

def authenticate(conn, username, password):
    """Return the user row if username and password are correct and the account is active."""
    if not isinstance(username, str) or not isinstance(password, str):
        verify_password("x", _dummy_hash())
        return None
    user = db.get_user_by_username(conn, username)
    stored = user["password_hash"] if user is not None else _dummy_hash()
    password_ok = verify_password(password, stored)  # always runs a full PBKDF2
    if user is None or not password_ok or not user["active"]:
        return None
    return user


def login(conn, username, password, ttl_minutes=None):
    """On success return (raw_token, expires_at). On failure return None.
    The same None is returned for unknown user, wrong password, and inactive account."""
    user = authenticate(conn, username, password)
    if user is None:
        return None
    return issue_token(conn, user["id"], ttl_minutes)


# ----------------------------------------------------------------- tokens

def _secret_key():
    key = os.environ.get("HUB_SECRET_KEY", "")
    if not key:
        raise RuntimeError("HUB_SECRET_KEY is not set. Add it to your local .env file.")
    return key.encode("utf-8")


def token_ttl_minutes():
    """Token lifetime from HUB_TOKEN_TTL_MINUTES (default 60, clamped to 1..1440)."""
    try:
        minutes = int(os.environ.get("HUB_TOKEN_TTL_MINUTES", DEFAULT_TOKEN_TTL_MINUTES))
    except ValueError:
        minutes = DEFAULT_TOKEN_TTL_MINUTES
    return max(1, min(minutes, 1440))


def hash_token(raw_token):
    """What the database stores: HMAC-SHA256 of the raw token, keyed with HUB_SECRET_KEY."""
    return hmac.new(_secret_key(), raw_token.encode("utf-8"), hashlib.sha256).hexdigest()


def issue_token(conn, user_id, ttl_minutes=None):
    """Create a token for a user. Returns (raw_token, expires_at). Commits its own transaction."""
    minutes = ttl_minutes if ttl_minutes else token_ttl_minutes()
    raw_token = secrets.token_urlsafe(32)
    expires_at = (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat(timespec="seconds")
    with conn:
        db.delete_expired_tokens(conn)  # housekeeping on every login
        db.store_token(conn, hash_token(raw_token), user_id, expires_at)
    return raw_token, expires_at


def authenticate_token(conn, raw_token):
    """Return the user row for a valid, unexpired token of an active user, else None."""
    if not isinstance(raw_token, str) or not 20 <= len(raw_token) <= MAX_TOKEN_LENGTH:
        return None
    row = db.get_valid_token(conn, hash_token(raw_token))
    if row is None:
        return None
    user = db.get_user_by_id(conn, row["user_id"])
    if user is None or not user["active"]:
        return None
    return user


def revoke_token(conn, raw_token):
    """Log out: delete the token. Commits its own transaction."""
    if isinstance(raw_token, str) and 0 < len(raw_token) <= MAX_TOKEN_LENGTH:
        with conn:
            db.delete_token(conn, hash_token(raw_token))


def parse_bearer(auth_header):
    """Extract the token from 'Authorization: Bearer <token>'. Returns None if the header is malformed."""
    if not isinstance(auth_header, str):
        return None
    parts = auth_header.strip().split(" ")
    if len(parts) != 2 or parts[0].lower() != "bearer" or parts[1] == "":
        return None
    return parts[1]


# ------------------------------------------------------------------ roles

def authorize(conn, auth_header, allowed_roles):
    """Check who is calling and whether their role is allowed.

    Returns (user, None) on success, or (None, (status_code, message)) on failure:
        401 = no token, malformed header, bad token, expired token
        403 = valid user but the role is not in allowed_roles
    """
    unknown = set(allowed_roles) - set(db.ROLES)
    if unknown:
        raise ValueError(f"unknown role(s) in allowed_roles: {sorted(unknown)}")
    token = parse_bearer(auth_header)
    if token is None:
        return None, (401, "missing or malformed Authorization header (use: Bearer <token>)")
    user = authenticate_token(conn, token)
    if user is None:
        return None, (401, "invalid or expired token")
    if user["role"] not in allowed_roles:
        return None, (403, "your role is not allowed to do this")
    return user, None


def can_access_student(user, student_id):
    """Staff may view any student. A student may view only their own record."""
    if user["role"] == "staff":
        return True
    return user["role"] == "student" and user["student_id"] == student_id


# ---------------------------------------------------------------- masking

def mask_student_id(value):
    """R16: '2023-59928' becomes '2023-***28'. Defined once; every report and export uses it.

    A malformed value is masked too (everything except its last 2 characters),
    because reject logs can contain malformed IDs such as '2026-1234'.
    """
    if value is None:
        return ""
    text = str(value)
    if STUDENT_ID_RE.fullmatch(text):
        return f"{text[:5]}***{text[-2:]}"
    if len(text) <= 2:
        return "*" * len(text)
    return "*" * (len(text) - 2) + text[-2:]


def mask_ids_in_text(text):
    """Mask every well-formed student ID inside free text, e.g. reject reasons."""
    if text is None:
        return ""
    return _ID_IN_TEXT_RE.sub(lambda m: mask_student_id(m.group(0)), str(text))


# ====================================================================
# MANIFEST VERIFICATION (R14)  -- new in Step 2.3
# ====================================================================
#
# Order of checks in verify_manifest():
#   1. manifest file exists, is small, is valid JSON, has exactly the right keys/types
#   2. manifest["file"] equals the real file name
#   3. HMAC-SHA256 signature is valid (hmac.compare_digest)
#   4. SHA-256 of the RAW BYTES of the data file equals manifest["sha256"]
#   5. nonce has not been used before (read-only check)
# Step 6 (record count after parsing) is check_record_count(), called by the importer.
# The nonce is WRITTEN only by claim_nonce(), inside the import transaction, after success.

MANIFEST_SUFFIX = ".manifest.json"
MANIFEST_REQUIRED_KEYS = ("file", "source", "sha256", "record_count", "created_at", "nonce", "signature")
ALLOWED_SOURCES = ("accounting", "library")
MAX_MANIFEST_BYTES = 64 * 1024
MAX_DATA_BYTES = 10 * 1024 * 1024

_SHA256_RE = re.compile(r"[0-9a-f]{64}")
_NONCE_RE = re.compile(r"[0-9a-f]{16,64}")


class ManifestError(Exception):
    """A file must be rejected. `code` is a short machine-readable reason for the log."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def manifest_path_for(data_path):
    """The manifest sits next to the data file: <name>.manifest.json"""
    return str(data_path) + MANIFEST_SUFFIX


def hmac_key():
    """The manifest signing key from HUB_HMAC_KEY (.env). Refuses empty or placeholder values."""
    key = os.environ.get("HUB_HMAC_KEY", "")
    if not key:
        raise RuntimeError("HUB_HMAC_KEY is not set. Add it to your local .env file.")
    if key.startswith("change-me"):
        raise RuntimeError("HUB_HMAC_KEY is still the placeholder from .env.example. Put the real key in .env.")
    return key.encode("utf-8")


def canonical_manifest_bytes(manifest):
    """The exact bytes that are signed: manifest without 'signature', sorted keys, no spaces."""
    body = {k: v for k, v in manifest.items() if k != "signature"}
    return json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")


def compute_signature(manifest, key):
    """HMAC-SHA256 hex digest over the canonical manifest bytes. `key` is bytes."""
    return hmac.new(key, canonical_manifest_bytes(manifest), hashlib.sha256).hexdigest()


def sha256_hex(data):
    """SHA-256 of raw bytes. No text decoding, so line endings are never normalized."""
    return hashlib.sha256(data).hexdigest()


def load_manifest(manifest_path):
    """Read and parse the manifest JSON. Raises ManifestError on any problem."""
    path = Path(manifest_path)
    try:
        if path.stat().st_size > MAX_MANIFEST_BYTES:
            raise ManifestError("MANIFEST_BAD_JSON", "manifest file is too large")
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ManifestError("MANIFEST_MISSING", f"manifest not found: {path.name}")
    except OSError:
        raise ManifestError("MANIFEST_MISSING", f"manifest cannot be read: {path.name}")
    except UnicodeDecodeError:
        raise ManifestError("MANIFEST_BAD_JSON", "manifest is not valid UTF-8 text")
    try:
        manifest = json.loads(text)
    except ValueError:
        raise ManifestError("MANIFEST_BAD_JSON", "manifest is not valid JSON")
    if not isinstance(manifest, dict):
        raise ManifestError("MANIFEST_BAD_JSON", "manifest must be a JSON object")
    return manifest


def validate_manifest_fields(manifest):
    """Check 1: exactly the required keys, each with the right type and shape."""
    problems = []
    missing = [k for k in MANIFEST_REQUIRED_KEYS if k not in manifest]
    unknown = sorted(set(manifest) - set(MANIFEST_REQUIRED_KEYS))
    if missing:
        problems.append("missing keys: " + ", ".join(missing))
    if unknown:
        problems.append("unknown keys: " + ", ".join(str(k) for k in unknown))
    if problems:
        raise ManifestError("MANIFEST_KEYS", "; ".join(problems))

    if not isinstance(manifest["file"], str) or manifest["file"] == "":
        problems.append("file must be a non-empty string")
    if manifest["source"] not in ALLOWED_SOURCES:
        problems.append("source must be one of: " + ", ".join(ALLOWED_SOURCES))
    if not isinstance(manifest["sha256"], str) or _SHA256_RE.fullmatch(manifest["sha256"]) is None:
        problems.append("sha256 must be 64 lowercase hex characters")
    count = manifest["record_count"]
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        problems.append("record_count must be a whole number >= 0")
    created = manifest["created_at"]
    if not isinstance(created, str):
        problems.append("created_at must be an ISO date-time string")
    else:
        try:
            datetime.fromisoformat(created)
        except ValueError:
            problems.append("created_at is not a valid ISO date-time")
    if not isinstance(manifest["nonce"], str) or _NONCE_RE.fullmatch(manifest["nonce"]) is None:
        problems.append("nonce must be 16-64 lowercase hex characters")
    if not isinstance(manifest["signature"], str) or _SHA256_RE.fullmatch(manifest["signature"]) is None:
        problems.append("signature must be 64 lowercase hex characters")
    if problems:
        raise ManifestError("MANIFEST_KEYS", "; ".join(problems))


def verify_manifest(conn, data_path, key=None, expected_source=None):
    """Run checks 1-5 on a drop-folder file. Returns (manifest, data_bytes) on success.

    The importer must parse `data_bytes` (the exact bytes that were hashed), never re-open
    the file. Raises ManifestError (with .code) when the file must be rejected.
    This function only READS the nonce table. Call claim_nonce() after a successful import.
    """
    data_path = Path(data_path)
    manifest = load_manifest(manifest_path_for(data_path))
    validate_manifest_fields(manifest)                                   # check 1

    if manifest["file"] != data_path.name:                               # check 2
        raise ManifestError(
            "FILENAME_MISMATCH",
            f"manifest is for '{manifest['file']}' but the file is '{data_path.name}'")

    if key is None:
        key = hmac_key()
    elif isinstance(key, str):
        key = key.encode("utf-8")
    expected_sig = compute_signature(manifest, key)                      # check 3
    if not hmac.compare_digest(expected_sig.encode("ascii"), manifest["signature"].encode("ascii")):
        raise ManifestError("BAD_SIGNATURE", "manifest signature is invalid (wrong key or manifest edited)")

    try:                                                                 # read the data ONCE
        if data_path.stat().st_size > MAX_DATA_BYTES:
            raise ManifestError("DATA_TOO_LARGE", "data file is larger than the allowed limit")
        data = data_path.read_bytes()
    except FileNotFoundError:
        raise ManifestError("DATA_MISSING", f"data file not found: {data_path.name}")
    except OSError:
        raise ManifestError("DATA_MISSING", f"data file cannot be read: {data_path.name}")

    actual_hash = sha256_hex(data)                                       # check 4
    if not hmac.compare_digest(actual_hash.encode("ascii"), manifest["sha256"].encode("ascii")):
        raise ManifestError("HASH_MISMATCH", "file was altered after signing (SHA-256 mismatch)")

    if expected_source is not None and manifest["source"] != expected_source:
        raise ManifestError(
            "SOURCE_MISMATCH",
            f"expected source '{expected_source}' but manifest says '{manifest['source']}'")

    if db.is_nonce_used(conn, manifest["nonce"]):                        # check 5
        raise ManifestError("REPLAY", "nonce was already used: this file was imported before (replay)")

    return manifest, data


def check_record_count(manifest, actual_count):
    """Check 6: after parsing, the number of records must equal the signed record_count."""
    if actual_count != manifest["record_count"]:
        raise ManifestError(
            "COUNT_MISMATCH",
            f"manifest says {manifest['record_count']} records but {actual_count} were parsed")


def claim_nonce(conn, manifest):
    """Write the nonce. Call INSIDE the import transaction, after the import succeeded.
    Raises ManifestError('REPLAY') if someone else claimed it first, so the caller rolls back."""
    if not db.record_nonce(conn, manifest["nonce"], manifest["source"], manifest["file"]):
        raise ManifestError("REPLAY", "nonce was already used: this file was imported before (replay)")