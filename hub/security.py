"""Security layer for the DNSC e-Clearance Hub (R11, R12, R16).

Contents:
  * PBKDF2-HMAC-SHA256 password hashing with a random salt (R12)
  * login, token issue, token check, token revoke (R12)
  * role checks: 401 for no/invalid token, 403 for wrong role (R12)
  * student ID validation (R11) and masking (R16)

Rules this file follows:
  * Passwords and raw tokens are never logged, printed, or stored.
  * Raw tokens are stored only as HMAC-SHA256(HUB_SECRET_KEY, token).
  * Secrets come from environment variables (.env), never from code.
"""
import functools
import hashlib
import hmac
import os
import re
import secrets
from datetime import datetime, timedelta, timezone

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