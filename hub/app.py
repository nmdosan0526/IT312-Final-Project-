"""Flask app for the DNSC e-Clearance Hub REST API (R7, R11, R12, R13).

Step 5.1a contains: app factory, one error format, body limit, JSON field
checks, role decorator, GET /health, POST /auth/login, POST /auth/logout.
Business endpoints (clearance, holds, sync, deadline, imports) come in 5.1b.

Data-flow rule: clients reach data ONLY through this API. All SQL stays in hub/db.py.
"""
import functools
import os
import sqlite3

from flask import Blueprint, Flask, current_app, g, jsonify, request
from werkzeug.exceptions import HTTPException, MethodNotAllowed

from hub import db, security
from hub.ratelimit import FailureLimiter

API_PREFIX = "/api/v1"
MAX_BODY_BYTES = 16 * 1024          # D93
LOGIN_WINDOW_SECONDS = 300          # D90
LOGIN_MAX_FAILURES_PER_USER = 5
LOGIN_MAX_FAILURES_PER_IP = 20
MAX_USERNAME_LENGTH = 64
MAX_PASSWORD_LENGTH = 200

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


api = Blueprint("api", __name__)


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


def create_app(db_path=None, user_limiter=None, ip_limiter=None):
    """Build the Flask app. Tests pass a temp db_path and their own limiters (D91)."""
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
    return app