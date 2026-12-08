"""Flask app for the DNSC e-Clearance Hub REST API (R5, R6, R7, R10, R11, R12, R13, R16).

Step 5.1a: app factory, one error format, body limit, JSON field checks, role
decorator, GET /health, POST /auth/login, POST /auth/logout.
Step 5.1b: GET clearance, POST holds, POST release, GET imports.
Step 5.1c: GET deadline, POST sync/registrar.
Step 5.2:  GET exports/clearance, GET exports/rejects (CSV or JSON, IDs masked).

Data-flow rule: clients reach data ONLY through this API. All SQL stays in hub/db.py.
Only /deadline and /sync/registrar talk to the outside world.
"""
import functools
import os
import re
import sqlite3
import threading
import time
from datetime import date
from pathlib import Path

from flask import Blueprint, Flask, Response, current_app, g, jsonify, request, send_from_directory
from werkzeug.exceptions import HTTPException, MethodNotAllowed

from clients.holidays_client import (MAX_WORKING_DAYS, HolidayCalendar, HolidaysClient,
                                     HolidaysError, calculate_deadline, parse_date)
from clients.registrar_client import RegistrarClient, RegistrarError
from hub import clearance, db, registrar_sync, reports, security
from hub.ratelimit import FailureLimiter

API_PREFIX = "/api/v1"
MAX_BODY_BYTES = 16 * 1024          # D93
LOGIN_WINDOW_SECONDS = 300          # D90
LOGIN_MAX_FAILURES_PER_USER = 5
LOGIN_MAX_FAILURES_PER_IP = 20
MAX_USERNAME_LENGTH = 64
MAX_PASSWORD_LENGTH = 200

MIN_HOLD_REASON_LENGTH = 3          # D100
MAX_HOLD_REASON_LENGTH = 200
HOLD_ID_RE = re.compile(r"[0-9]{1,9}")   # D103
QUERY_INT_RE = re.compile(r"[0-9]{1,6}")
IMPORTS_DEFAULT_LIMIT = 20          # D104
IMPORTS_MAX_LIMIT = 100

# D107: start year limited so start + 366 working days never leaves the 2000-2100 holiday range.
DEADLINE_MIN_START = date(2000, 1, 1)
DEADLINE_MAX_START = date(2098, 12, 31)

SYNC_MAX_ATTEMPTS = 2               # D88, D109: lowered from the client's default of 4
SYNC_MAX_TOTAL_WAIT = 10.0          # D110: seconds of Retry-After waiting allowed per sync
SYNC_RETRY_AFTER = "10"             # D111

_HTTP_ERRORS = {
    400: ("BAD_REQUEST", "bad request"),
    404: ("NOT_FOUND", "no such endpoint"),
    405: ("METHOD_NOT_ALLOWED", "method not allowed for this endpoint"),
    413: ("TOO_LARGE", "request body is too large"),
}


class ApiError(Exception):
    """Raise this anywhere in a request; the handler turns it into the standard JSON error."""

    def __init__(self, status, code, message, headers=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.headers = headers or {}


def error_response(status, code, message, headers=None):
    response = jsonify({"error": {"code": code, "message": message}})
    response.status_code = status
    for name, value in (headers or {}).items():
        response.headers[name] = value
    return response


def get_db():
    """One SQLite connection per request, closed automatically at the end (D91)."""
    if "db" not in g:
        g.db = db.connect(current_app.config["HUB_DB_PATH"])
    return g.db


def require_roles(*roles):
    """Decorator: the caller must send a valid token whose role is in `roles`.
    401 = no/bad/expired token, 403 = wrong role (D26, D94). Sets g.user."""
    unknown = set(roles) - set(db.ROLES)
    if unknown or not roles:
        raise ValueError(f"require_roles needs roles from {db.ROLES}")

    def decorator(view):
        @functools.wraps(view)
        def wrapper(*args, **kwargs):
            user, failure = security.authorize(get_db(), request.headers.get("Authorization"), roles)
            if failure is not None:
                status, message = failure
                if status == 401:
                    raise ApiError(401, "UNAUTHORIZED", message, {"WWW-Authenticate": "Bearer"})
                raise ApiError(403, "FORBIDDEN", message)
            g.user = user
            return view(*args, **kwargs)
        return wrapper
    return decorator


def read_json_object(allowed, required=()):
    """Return the request body as a dict, or raise 400.
    Rejects: wrong content type, invalid JSON, non-object JSON, unknown fields (R11, D93)."""
    if not request.is_json:
        raise ApiError(400, "BAD_JSON", "send a JSON object with Content-Type: application/json")
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError(400, "BAD_JSON", "request body must be a valid JSON object")
    unknown = sorted(str(key)[:40] for key in data if key not in allowed)
    if unknown:
        raise ApiError(400, "UNKNOWN_FIELD", "unknown field(s): " + ", ".join(unknown[:5]))
    missing = [name for name in required if name not in data]
    if missing:
        raise ApiError(400, "MISSING_FIELD", "missing field(s): " + ", ".join(missing))
    return data


def check_query_params(allowed):
    """Reject any query parameter that is not in the allow-list (R11, D104)."""
    unknown = sorted(str(key)[:40] for key in request.args if key not in allowed)
    if unknown:
        raise ApiError(400, "UNKNOWN_PARAM", "unknown query parameter(s): " + ", ".join(unknown[:5]))


def query_int(name, default, low, high):
    """Strict whole-number query parameter: digits only, given once, within low..high.
    Returns `default` when the parameter is absent."""
    values = request.args.getlist(name)
    if not values:
        return default
    if len(values) > 1 or QUERY_INT_RE.fullmatch(values[0]) is None:
        raise ApiError(400, "BAD_PARAM", f"{name} must be one whole number")
    number = int(values[0])
    if not low <= number <= high:
        raise ApiError(400, "BAD_PARAM", f"{name} must be between {low} and {high}")
    return number


def query_choice(name, allowed, default=None):
    """Query parameter that must be exactly one of `allowed` (allow-list, R11, D115).
    Returns `default` when the parameter is absent."""
    values = request.args.getlist(name)
    if not values:
        return default
    if len(values) > 1 or values[0] not in allowed:
        raise ApiError(400, "BAD_PARAM", f"{name} must be one of: " + ", ".join(allowed))
    return values[0]


def check_student_id(student_id):
    if not security.is_valid_student_id(student_id):
        raise ApiError(400, "INVALID_STUDENT_ID", "student ID must look like 2025-12345")


def parse_hold_id(text):
    if HOLD_ID_RE.fullmatch(text) is None:
        raise ApiError(400, "INVALID_HOLD_ID", "hold id must be a whole number")
    return int(text)


def hold_to_dict(row):
    """Public view of a hold. No user ids are shown (D102)."""
    return {
        "hold_id": row["id"],
        "student_id": row["student_id"],
        "office": row["office"],
        "reason": row["reason"],
        "placed_at": row["placed_at"],
        "released_at": row["released_at"],
        "active": row["released_at"] is None,
    }


def import_run_to_dict(row):
    """Public view of an import run. Free text goes through ID masking (R16, D104)."""
    message = row["message"]
    return {
        "id": row["id"],
        "source": row["source"],
        "file_name": security.mask_ids_in_text(row["file_name"]),
        "status": row["status"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "records_total": row["records_total"],
        "records_accepted": row["records_accepted"],
        "records_rejected": row["records_rejected"],
        "message": None if message is None else security.mask_ids_in_text(message),
    }


def export_response(fmt, name, columns, records, extra=None):
    """CSV download or JSON document for a list of flat, already-masked records (R10, D120)."""
    if fmt == "csv":
        response = Response(reports.to_csv(columns, records), mimetype="text/csv")
        response.headers["Content-Disposition"] = f'attachment; filename="{name}_{reports.report_stamp()}.csv"'
        return response
    payload = {"generated_at": db.now_iso(), "count": len(records)}
    payload.update(extra or {})
    payload["rows"] = records
    return jsonify(payload)


def make_budgeted_sleep(total_seconds, sleeper=time.sleep):
    """A sleep() that stops waiting once `total_seconds` have been used up (D110).

    The Registrar client calls this between 503 retries. When the budget is gone the wait
    is 0, so the remaining attempts finish immediately and the request ends quickly.
    """
    remaining = [float(total_seconds)]

    def budgeted_sleep(seconds):
        wait = min(float(seconds), remaining[0])
        if wait > 0:
            remaining[0] -= wait
            sleeper(wait)

    return budgeted_sleep


def default_registrar_client():
    """Fresh Registrar client for one sync: few attempts, limited total waiting (D109, D110)."""
    return RegistrarClient(max_attempts=SYNC_MAX_ATTEMPTS, sleep=make_budgeted_sleep(SYNC_MAX_TOTAL_WAIT))


def registrar_failure(exc):
    """Turn a RegistrarError into an ApiError. Only the short code is shown (D111, R13)."""
    current_app.logger.warning("Registrar sync failed: %s", exc.code)
    if exc.code in ("UNAVAILABLE", "CONNECTION"):
        return ApiError(503, "UPSTREAM_UNAVAILABLE",
                        "the Registrar API is not available right now; try again later",
                        {"Retry-After": SYNC_RETRY_AFTER})
    if exc.code == "CONFIG":
        return ApiError(500, "SYNC_NOT_CONFIGURED", "the Hub is not configured to reach the Registrar")
    return ApiError(502, "UPSTREAM_ERROR", f"the Registrar answered in an unexpected way ({exc.code})")


api = Blueprint("api", __name__)


# ------------------------------------------------------------ health, auth

@api.get("/health")
def health():
    try:
        get_db().execute("SELECT 1").fetchone()
    except sqlite3.Error:
        raise ApiError(503, "DB_UNAVAILABLE", "database is not available")
    return jsonify({"status": "ok", "time": db.now_iso()})


@api.post("/auth/login")
def login():
    data = read_json_object(("username", "password"), ("username", "password"))
    username, password = data["username"], data["password"]
    if not isinstance(username, str) or not isinstance(password, str):
        raise ApiError(400, "BAD_FIELD", "username and password must be text")
    if not 1 <= len(username) <= MAX_USERNAME_LENGTH or not 1 <= len(password) <= MAX_PASSWORD_LENGTH:
        raise ApiError(400, "BAD_FIELD", "username or password has an invalid length")

    user_limiter, ip_limiter = current_app.extensions["hub_limiters"]
    user_key = username.lower()
    ip_key = request.remote_addr or "unknown"   # no X-Forwarded-For: no proxy in front (D97)

    # Check the block BEFORE running PBKDF2 (D90).
    wait = max(user_limiter.retry_after(user_key), ip_limiter.retry_after(ip_key))
    if wait:
        raise ApiError(429, "TOO_MANY_ATTEMPTS", "too many failed logins; try again later",
                       {"Retry-After": str(wait)})

    conn = get_db()
    result = security.login(conn, username, password)
    if result is None:
        user_limiter.record_failure(user_key)
        ip_limiter.record_failure(ip_key)
        # Same message for unknown user, wrong password, inactive account (D24).
        raise ApiError(401, "INVALID_CREDENTIALS", "invalid username or password")

    user_limiter.reset(user_key)
    token, expires_at = result
    user = security.authenticate_token(conn, token)
    return jsonify({"token": token, "token_type": "Bearer", "expires_at": expires_at,
                    "role": user["role"]})


@api.post("/auth/logout")
@require_roles("student", "staff")
def logout():
    token = security.parse_bearer(request.headers.get("Authorization"))
    security.revoke_token(get_db(), token)
    return "", 204


# --------------------------------------------------------------- clearance

@api.get("/students/<student_id>/clearance")
@require_roles("student", "staff")
def student_clearance(student_id):
    # Order matters (D87): 401 -> role -> 403 not yours -> 400 bad format -> 404 unknown.
    if not security.can_access_student(g.user, student_id):
        raise ApiError(403, "FORBIDDEN", "you may view only your own clearance")
    check_student_id(student_id)
    result = clearance.compute_overall(get_db(), student_id)
    if result is None:
        raise ApiError(404, "STUDENT_NOT_FOUND", "no such student")
    return jsonify(result)   # full ID: the caller is the owner or staff (D99)


# ------------------------------------------------------------------- holds

@api.post("/students/<student_id>/holds")
@require_roles("staff")
def create_hold(student_id):
    check_student_id(student_id)
    data = read_json_object(("office", "reason"), ("office", "reason"))
    office, reason = data["office"], data["reason"]
    if not isinstance(office, str) or office not in db.OFFICES:
        raise ApiError(400, "BAD_FIELD", "office must be one of: " + ", ".join(db.OFFICES))
    if not isinstance(reason, str):
        raise ApiError(400, "BAD_FIELD", "reason must be text")
    reason = reason.strip()
    if not MIN_HOLD_REASON_LENGTH <= len(reason) <= MAX_HOLD_REASON_LENGTH or not reason.isprintable():
        raise ApiError(400, "BAD_FIELD",
                       f"reason must be {MIN_HOLD_REASON_LENGTH}-{MAX_HOLD_REASON_LENGTH} "
                       "printable characters (no line breaks)")

    conn = get_db()
    if not db.student_exists(conn, student_id):
        raise ApiError(404, "STUDENT_NOT_FOUND", "no such student")
    for hold in db.list_active_holds(conn, student_id):
        if hold["office"] == office and hold["reason"] == reason:
            raise ApiError(409, "DUPLICATE_HOLD", "the same hold is already active for this student")

    with conn:
        hold_id = db.add_hold(conn, student_id, office, reason, g.user["id"])
    return jsonify(hold_to_dict(db.get_hold(conn, hold_id))), 201


@api.post("/holds/<hold_id>/release")
@require_roles("staff")
def release_hold_view(hold_id):
    hold_id = parse_hold_id(hold_id)
    conn = get_db()
    hold = db.get_hold(conn, hold_id)
    if hold is None:
        raise ApiError(404, "HOLD_NOT_FOUND", "no such hold")
    if hold["released_at"] is not None:
        raise ApiError(409, "ALREADY_RELEASED", "this hold was already released")
    with conn:
        released = db.release_hold(conn, hold_id, g.user["id"])
    if not released:   # someone else released it between our check and our UPDATE
        raise ApiError(409, "ALREADY_RELEASED", "this hold was already released")
    return jsonify(hold_to_dict(db.get_hold(conn, hold_id)))


# ----------------------------------------------------------------- imports

@api.get("/imports")
@require_roles("staff")
def list_imports():
    check_query_params(("limit",))
    limit = query_int("limit", IMPORTS_DEFAULT_LIMIT, 1, IMPORTS_MAX_LIMIT)
    runs = [import_run_to_dict(row) for row in db.list_import_runs(get_db(), limit)]
    return jsonify({"count": len(runs), "imports": runs})


# ----------------------------------------------------------------- exports

@api.get("/exports/clearance")
@require_roles("staff")
def export_clearance():
    """Clearance report for all students, CSV or JSON, IDs masked (R10, R16, D115-D117)."""
    check_query_params(("format", "overall", "program"))
    fmt = query_choice("format", reports.EXPORT_FORMATS, "json")
    overall = query_choice("overall", clearance.OVERALL_VALUES)
    program = query_choice("program", db.PROGRAMS)

    results = clearance.compute_all(get_db())
    records = [reports.clearance_record(r) for r in results
               if (overall is None or r["overall"] == overall)
               and (program is None or r["program_code"] == program)]
    return export_response(fmt, "clearance", reports.CLEARANCE_COLUMNS, records,
                           {"filters": {"overall": overall, "program": program}})


@api.get("/exports/rejects")
@require_roles("staff")
def export_rejects():
    """Reject log of the newest import runs, CSV or JSON, IDs masked (R9, R10, R16, D121)."""
    check_query_params(("format", "runs"))
    fmt = query_choice("format", reports.EXPORT_FORMATS, "json")
    runs = query_int("runs", IMPORTS_DEFAULT_LIMIT, 1, IMPORTS_MAX_LIMIT)

    conn = get_db()
    records = []
    for run in db.list_import_runs(conn, runs):          # newest run first
        for rej in db.list_rejects(conn, run["id"]):
            records.append(reports.reject_record(run, rej))
    return export_response(fmt, "rejects", reports.REJECT_COLUMNS, records, {"runs_considered": runs})


# ---------------------------------------------------------------- deadline

@api.get("/deadline")
@require_roles("student", "staff")
def deadline():
    """Working-day deadline (R6): start day not counted, weekends and PH holidays skipped (D49)."""
    check_query_params(("start", "days"))
    starts = request.args.getlist("start")
    if not starts:
        raise ApiError(400, "MISSING_PARAM", "start is required (YYYY-MM-DD)")
    if len(starts) > 1:
        raise ApiError(400, "BAD_PARAM", "start must be given once")
    try:
        start = parse_date(starts[0])
    except ValueError:
        raise ApiError(400, "BAD_PARAM", "start must look like 2026-11-27")
    if not DEADLINE_MIN_START <= start <= DEADLINE_MAX_START:
        raise ApiError(400, "BAD_PARAM", "start must be between 2000-01-01 and 2098-12-31")
    days = query_int("days", None, 0, MAX_WORKING_DAYS)
    if days is None:
        raise ApiError(400, "MISSING_PARAM", f"days is required (0 to {MAX_WORKING_DAYS})")

    calendar = HolidayCalendar(current_app.extensions["hub_holidays_client"])
    try:
        result = calculate_deadline(start, days, calendar)
    except HolidaysError as exc:
        current_app.logger.warning("Holiday data failed: %s", exc.code)
        raise ApiError(503, "UPSTREAM_UNAVAILABLE", "holiday data is not available right now")
    except ValueError:
        raise ApiError(400, "BAD_PARAM", "start or days is not valid")
    return jsonify(result)   # includes skipped, data_sources and warnings (D50)


# ----------------------------------------------------------- registrar sync

@api.post("/sync/registrar")
@require_roles("staff")
def sync_registrar():
    """Fetch the whole student list from the Registrar API and upsert it (R5, R9)."""
    if request.get_data():
        raise ApiError(400, "UNEXPECTED_BODY", "this endpoint takes no request body")
    lock = current_app.extensions["hub_sync_lock"]
    if not lock.acquire(blocking=False):
        raise ApiError(409, "SYNC_IN_PROGRESS", "another Registrar sync is already running")
    try:
        try:
            client = current_app.extensions["hub_registrar_factory"]()
            try:
                students = client.fetch_all_students()
            finally:
                close = getattr(client, "close", None)
                if close is not None:
                    close()
        except RegistrarError as exc:
            raise registrar_failure(exc)
        summary = registrar_sync.sync_students(get_db(), students)
    finally:
        lock.release()
    return jsonify(summary)


def create_app(db_path=None, user_limiter=None, ip_limiter=None,
               holidays_client=None, registrar_client_factory=None):
    """Build the Flask app. Tests pass a temp db_path, their own limiters and fake clients (D91, D108)."""
    if not os.environ.get("HUB_SECRET_KEY"):
        raise RuntimeError("HUB_SECRET_KEY is not set. Add it to your local .env file.")
    path = str(db_path or db.get_db_path())
    if path == ":memory:":
        raise ValueError("':memory:' is not supported (every connection would see an empty database); use a file")

    app = Flask(__name__)
    app.config["HUB_DB_PATH"] = path
    app.config["MAX_CONTENT_LENGTH"] = MAX_BODY_BYTES
    app.extensions["hub_limiters"] = (
        user_limiter or FailureLimiter(LOGIN_MAX_FAILURES_PER_USER, LOGIN_WINDOW_SECONDS),
        ip_limiter or FailureLimiter(LOGIN_MAX_FAILURES_PER_IP, LOGIN_WINDOW_SECONDS),
    )
    # One holidays client per app so its memory cache is shared (D108). A bad HOLIDAYS_BASE_URL
    # fails here, at startup, not in the middle of a request.
    app.extensions["hub_holidays_client"] = holidays_client if holidays_client is not None else HolidaysClient()
    # The Registrar client is built per sync (D114), so a missing key shows up as 500 SYNC_NOT_CONFIGURED.
    app.extensions["hub_registrar_factory"] = registrar_client_factory or default_registrar_client
    app.extensions["hub_sync_lock"] = threading.Lock()   # D112

    conn = db.connect(path)
    try:
        db.init_db(conn)
    finally:
        conn.close()

    @app.before_request
    def reject_big_bodies():
        if request.content_length is not None and request.content_length > MAX_BODY_BYTES:
            raise ApiError(413, "TOO_LARGE", "request body is too large")

    @app.after_request
    def add_security_headers(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.teardown_appcontext
    def close_db(_exc):
        conn_ = g.pop("db", None)
        if conn_ is not None:
            conn_.close()

    @app.errorhandler(ApiError)
    def handle_api_error(err):
        return error_response(err.status, err.code, err.message, err.headers)

    @app.errorhandler(HTTPException)
    def handle_http_error(err):
        status = err.code or 500
        code, message = _HTTP_ERRORS.get(status, ("HTTP_ERROR", "request could not be processed"))
        response = error_response(status, code, message)
        if isinstance(err, MethodNotAllowed) and err.valid_methods:
            response.headers["Allow"] = ", ".join(err.valid_methods)
        return response

    @app.errorhandler(Exception)
    def handle_unexpected(err):
        app.logger.exception("unhandled error")   # traceback goes to the server log only
        return error_response(500, "INTERNAL", "internal server error")

    app.register_blueprint(api, url_prefix=API_PREFIX)

    # Serve UI from public/ folder (same origin, no CORS)
    PUBLIC_DIR = Path(__file__).resolve().parent.parent / 'public'

    @app.get('/')
    def serve_ui():
        return send_from_directory(PUBLIC_DIR, 'index.html')

    @app.get('/<path:path>')
    def serve_static(path):
        return send_from_directory(PUBLIC_DIR, path)

    return app


if __name__ == "__main__":
    import os
    from dotenv import load_dotenv
    from pathlib import Path

    # Load .env from project root
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")

    app = create_app()
    port = int(os.environ.get("HUB_PORT", "8000"))
    app.run(host="127.0.0.1", port=port, debug=True)