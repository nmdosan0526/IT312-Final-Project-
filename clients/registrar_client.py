"""Registrar API client (R5).

Handles: pagination, X-API-Key header, timeouts, 400/401/404, 503 + Retry-After retries,
and bad JSON. The API key is never logged or placed in an error message.

Retry policy (decision D37):
  * Retry ONLY on HTTP 503, up to MAX_ATTEMPTS total, waiting the Retry-After value
    (fallback 2 s, capped at 30 s).
  * Never retry 400, 401, 404 or any other status: repeating a bad request is pointless.
  * Timeouts and connection errors are not retried; they raise RegistrarConnectionError.
"""
import math
import os
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

DEFAULT_BASE_URL = "http://127.0.0.1:8001/api/v1"
CONNECT_TIMEOUT = 3.0
READ_TIMEOUT = 10.0
MAX_ATTEMPTS = 4
DEFAULT_RETRY_WAIT = 2.0
MAX_RETRY_WAIT = 30.0
PAGE_SIZE = 20          # the mock allows 1..20
MAX_PAGES = 100         # safety stop against endless paging

_STUDENT_ID_RE = re.compile(r"[0-9]{4}-[0-9]{5}")
_PAGE_KEYS = ("page", "size", "total", "has_next", "data")


class RegistrarError(Exception):
    """Base class. `code` is a short label, `status` the HTTP status if there was one."""
    code = "REGISTRAR_ERROR"

    def __init__(self, message, status=None):
        super().__init__(message)
        self.message = message
        self.status = status


class RegistrarConfigError(RegistrarError):
    code = "CONFIG"


class RegistrarBadRequest(RegistrarError):       # HTTP 400
    code = "BAD_REQUEST"


class RegistrarAuthError(RegistrarError):        # HTTP 401
    code = "AUTH_FAILED"


class RegistrarNotFound(RegistrarError):         # HTTP 404
    code = "NOT_FOUND"


class RegistrarUnavailable(RegistrarError):      # HTTP 503 on every attempt
    code = "UNAVAILABLE"


class RegistrarServerError(RegistrarError):      # any other unexpected status
    code = "SERVER_ERROR"


class RegistrarConnectionError(RegistrarError):  # timeout, DNS failure, refused connection
    code = "CONNECTION"


class RegistrarBadResponse(RegistrarError):      # bad JSON or wrong shape
    code = "BAD_RESPONSE"


def parse_retry_after(value, default=DEFAULT_RETRY_WAIT, maximum=MAX_RETRY_WAIT):
    """Turn a Retry-After header into seconds to wait.

    Accepts seconds ("2") or an HTTP date. Missing, garbage, negative, nan or inf values
    give `default`. The result never exceeds `maximum`.
    """
    if value is None:
        return default
    text = str(value).strip()
    try:
        seconds = float(text)
    except ValueError:
        try:
            when = parsedate_to_datetime(text)
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            seconds = (when - datetime.now(timezone.utc)).total_seconds()
        except (TypeError, ValueError):
            return default
    if not math.isfinite(seconds) or seconds < 0:
        return default
    return min(seconds, maximum)


def _error_text(resp):
    """Best-effort short error message from an error response. Never raises."""
    try:
        body = resp.json()
    except ValueError:
        return ""
    if isinstance(body, dict) and isinstance(body.get("error"), str):
        return body["error"][:200]
    return ""


class RegistrarClient:
    def __init__(self, base_url=None, api_key=None, session=None, sleep=time.sleep,
                 max_attempts=MAX_ATTEMPTS, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT)):
        base_url = base_url or os.environ.get("REGISTRAR_BASE_URL") or DEFAULT_BASE_URL
        api_key = api_key if api_key is not None else os.environ.get("REGISTRAR_API_KEY", "")
        if not api_key:
            raise RegistrarConfigError("REGISTRAR_API_KEY is not set. Add it to your local .env file.")
        if api_key.startswith("change-me"):
            raise RegistrarConfigError("REGISTRAR_API_KEY is still the placeholder from .env.example.")
        if not base_url.startswith(("http://", "https://")):
            raise RegistrarConfigError("REGISTRAR_BASE_URL must start with http:// or https://")
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key
        self.session = session if session is not None else requests.Session()
        self.sleep = sleep
        self.max_attempts = max(1, int(max_attempts))
        self.timeout = timeout

    # --------------------------------------------------------- context manager
    def close(self):
        close = getattr(self.session, "close", None)
        if close:
            close()

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()

    # --------------------------------------------------------------- core call
    def _request(self, path, params=None):
        """GET one endpoint with timeout, error mapping and 503 retries. Returns parsed JSON."""
        url = self.base_url + path
        headers = {"X-API-Key": self._api_key, "Accept": "application/json"}

        for attempt in range(1, self.max_attempts + 1):
            try:
                resp = self.session.get(url, params=params, headers=headers, timeout=self.timeout)
            except requests.exceptions.Timeout:
                raise RegistrarConnectionError("the Registrar API timed out")
            except requests.exceptions.RequestException as exc:
                raise RegistrarConnectionError(f"cannot reach the Registrar API ({type(exc).__name__})")

            status = resp.status_code

            if status == 503:
                if attempt == self.max_attempts:
                    raise RegistrarUnavailable(
                        f"Registrar API still busy after {self.max_attempts} attempts", status=503)
                self.sleep(parse_retry_after(resp.headers.get("Retry-After")))
                continue

            if status == 200:
                try:
                    return resp.json()
                except ValueError:
                    raise RegistrarBadResponse("Registrar API sent a 200 response that is not valid JSON",
                                               status=200)

            detail = _error_text(resp)
            suffix = f": {detail}" if detail else ""
            if status == 400:
                raise RegistrarBadRequest("Registrar rejected the request (400)" + suffix, status=400)
            if status == 401:
                raise RegistrarAuthError("Registrar rejected the API key (401)" + suffix, status=401)
            if status == 404:
                raise RegistrarNotFound("Registrar says it does not exist (404)" + suffix, status=404)
            raise RegistrarServerError(f"Registrar answered with unexpected status {status}" + suffix,
                                       status=status)

        raise RegistrarUnavailable("Registrar API unavailable", status=503)  # not reachable; keeps linters calm

    # ---------------------------------------------------------------- endpoints
    def health(self):
        """True if the Registrar reports status ok."""
        body = self._request("/health")
        if not isinstance(body, dict) or body.get("status") != "ok":
            raise RegistrarBadResponse("unexpected /health response")
        return True

    def fetch_page(self, page=1, size=PAGE_SIZE):
        """One page of students. Returns the validated response dict."""
        if isinstance(page, bool) or not isinstance(page, int) or page < 1:
            raise ValueError("page must be an integer >= 1")
        if isinstance(size, bool) or not isinstance(size, int) or not 1 <= size <= PAGE_SIZE:
            raise ValueError(f"size must be an integer from 1 to {PAGE_SIZE}")
        body = self._request("/students", {"page": page, "size": size})
        self._check_page_shape(body, page)
        return body

    @staticmethod
    def _check_page_shape(body, page):
        if not isinstance(body, dict):
            raise RegistrarBadResponse("students page is not a JSON object")
        missing = [k for k in _PAGE_KEYS if k not in body]
        if missing:
            raise RegistrarBadResponse("students page is missing: " + ", ".join(missing))
        total = body["total"]
        if isinstance(total, bool) or not isinstance(total, int) or total < 0:
            raise RegistrarBadResponse("students page has an invalid 'total'")
        if not isinstance(body["has_next"], bool):
            raise RegistrarBadResponse("students page has an invalid 'has_next'")
        if body["page"] != page:
            raise RegistrarBadResponse(f"asked for page {page} but received page {body['page']!r}")
        if not isinstance(body["data"], list) or not all(isinstance(s, dict) for s in body["data"]):
            raise RegistrarBadResponse("students page 'data' must be a list of objects")

    def fetch_all_students(self, size=PAGE_SIZE):
        """Follow has_next until the end. Returns the full list, or raises (never a partial list)."""
        students, seen_ids = [], set()
        page = 1
        while True:
            if page > MAX_PAGES:
                raise RegistrarBadResponse(f"more than {MAX_PAGES} pages; stopping")
            body = self.fetch_page(page, size)
            for record in body["data"]:
                student_id = record.get("student_id")
                if student_id in seen_ids:
                    raise RegistrarBadResponse("the same student appeared on two pages")
                seen_ids.add(student_id)
                students.append(record)
            if not body["has_next"]:
                break
            if not body["data"]:
                raise RegistrarBadResponse("has_next is true but the page is empty")
            page += 1
        if len(students) != body["total"]:
            raise RegistrarBadResponse(
                f"collected {len(students)} students but the API says total is {body['total']}")
        return students

    def get_student(self, student_id):
        """One student by ID. The ID format is checked BEFORE a URL is built."""
        if not isinstance(student_id, str) or _STUDENT_ID_RE.fullmatch(student_id) is None:
            raise ValueError("student_id must look like 2023-59928")
        record = self._request(f"/students/{student_id}")
        if not isinstance(record, dict) or record.get("student_id") != student_id:
            raise RegistrarBadResponse("student response does not match the requested ID")
        return record