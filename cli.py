#!/usr/bin/env python3
"""CLI client for the DNSC e-Clearance Hub REST API (R8, D127, D128, D129).

Talks ONLY to the Hub over HTTP. No direct database access. No hub.db imports.
Token stored in a per-user file outside the repo (~/.dnsc_hub_token).
Password only at a hidden prompt, never as a command-line argument.
Every request has a timeout. Errors show the API's code and message without a stack trace.
"""
import argparse
import getpass
import json
import os
import sys
from pathlib import Path
from typing import Any, Optional

import requests

# Default API base URL and token file location
DEFAULT_BASE_URL = "http://127.0.0.1:8000/api/v1"
DEFAULT_TIMEOUT = 10.0
TOKEN_FILE = Path.home() / ".dnsc_hub_token"


class HubError(Exception):
    """Raised when the Hub returns an error response."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class CLIError(Exception):
    """Raised for local CLI problems (config, usage, etc.)."""

    pass


def load_token() -> Optional[str]:
    """Read the token from the token file, or return None."""
    try:
        if TOKEN_FILE.is_file():
            return TOKEN_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    return None


def save_token(token: str) -> None:
    """Write the token to the token file (mode 0600)."""
    TOKEN_FILE.write_text(token, encoding="utf-8")
    try:
        TOKEN_FILE.chmod(0o600)
    except OSError:
        pass  # best effort on Windows


def clear_token() -> None:
    """Delete the token file if it exists."""
    try:
        TOKEN_FILE.unlink()
    except FileNotFoundError:
        pass


def build_url(base_url: str, path: str) -> str:
    """Join base URL and path, avoiding double slashes."""
    return base_url.rstrip("/") + "/" + path.lstrip("/")


def request_with_token(
    method: str,
    url: str,
    token: str,
    *,
    json_data: Optional[dict] = None,
    params: Optional[dict] = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict:
    """Make an HTTP request with Bearer token. Returns parsed JSON or raises HubError."""
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    if json_data is not None:
        headers["Content-Type"] = "application/json"
    try:
        resp = requests.request(
            method, url, headers=headers, json=json_data, params=params, timeout=timeout
        )
    except requests.exceptions.Timeout:
        raise CLIError(f"Request timed out after {timeout}s")
    except requests.exceptions.ConnectionError:
        raise CLIError(f"Cannot connect to the Hub at {url}")
    except requests.exceptions.RequestException as exc:
        raise CLIError(f"Request failed: {type(exc).__name__}")

    if resp.status_code >= 400:
        try:
            body = resp.json()
            if isinstance(body, dict) and isinstance(body.get("error"), dict):
                code = body["error"].get("code", f"HTTP_{resp.status_code}")
                message = body["error"].get("message", resp.text[:200])
            else:
                code, message = f"HTTP_{resp.status_code}", resp.text[:200]
        except ValueError:
            code, message = f"HTTP_{resp.status_code}", resp.text[:200]
        raise HubError(resp.status_code, code, message)

    if resp.status_code == 204:
        return {}
    try:
        return resp.json()
    except ValueError:
        raise HubError(resp.status_code, "BAD_RESPONSE", "Hub returned non-JSON on success")


def cmd_login(args) -> int:
    """Log in and save the token."""
    username = args.username or input("Username: ").strip()
    if not username:
        raise CLIError("username is required")
    password = getpass.getpass("Password: ")
    if not password:
        raise CLIError("password is required")

    url = build_url(args.base_url, "/auth/login")
    try:
        data = request_with_token("POST", url, token="", json_data={"username": username, "password": password})
    except HubError as exc:
        print(f"Login failed [{exc.code}]: {exc.message}", file=sys.stderr)
        return 1
    except CLIError as exc:
        print(f"Login failed: {exc}", file=sys.stderr)
        return 1

    token = data.get("token")
    if not token:
        print("Login failed: no token in response", file=sys.stderr)
        return 1
    save_token(token)
    print(f"Logged in as {username} (role: {data.get('role')}), token saved to {TOKEN_FILE}")
    return 0


def cmd_logout(args) -> int:
    """Log out: revoke token on server and delete local file."""
    token = load_token()
    if not token:
        print("Not logged in", file=sys.stderr)
        return 1

    url = build_url(args.base_url, "/auth/logout")
    try:
        request_with_token("POST", url, token, timeout=args.timeout)
    except HubError as exc:
        print(f"Logout failed [{exc.code}]: {exc.message}", file=sys.stderr)
        return 1
    except CLIError as exc:
        print(f"Logout failed: {exc}", file=sys.stderr)
        return 1

    clear_token()
    print("Logged out")
    return 0


def cmd_clearance(args) -> int:
    """Show clearance for a student."""
    token = load_token()
    if not token:
        print("Not logged in. Run 'cli.py login' first.", file=sys.stderr)
        return 1

    student_id = args.student_id
    if not student_id:
        raise CLIError("student ID is required (use: clearance <ID>)")

    url = build_url(args.base_url, f"/students/{student_id}/clearance")
    try:
        data = request_with_token("GET", url, token, timeout=args.timeout)
    except HubError as exc:
        print(f"Clearance lookup failed [{exc.code}]: {exc.message}", file=sys.stderr)
        return 1
    except CLIError as exc:
        print(f"Clearance lookup failed: {exc}", file=sys.stderr)
        return 1

    if args.format == "json":
        print(json.dumps(data, indent=2))
    else:
        # Compact human-readable summary
        print(f"Student: {data.get('student_id')} ({data.get('name')})")
        print(f"Program: {data.get('program_code')} Year {data.get('year_level')} Status: {data.get('student_status')}")
        print(f"Overall: {data.get('overall')} - {data.get('reason')}")
        print("Offices:")
        for office_name, office in data.get("offices", {}).items():
            status = office.get("status")
            reason = office.get("reason")
            if office_name == "library" and "unreturned_books" in office:
                print(f"  {office_name}: {status} - {reason} (books: {office['unreturned_books']}, fines: {office.get('amount', '0.00')})")
            elif office_name == "accounting" and "amount" in office:
                print(f"  {office_name}: {status} - {reason} (amount: {office['amount']})")
            else:
                print(f"  {office_name}: {status} - {reason}")
        if data.get("outstanding"):
            print("Outstanding items:")
            for item in data["outstanding"]:
                print(f"  - {item['office']} ({item['type']}): {item['detail']}")
    return 0


def cmd_hold(args) -> int:
    """Add or release a hold."""
    token = load_token()
    if not token:
        print("Not logged in. Run 'cli.py login' first.", file=sys.stderr)
        return 1

    if args.hold_action == "add":
        if not args.student_id or not args.office or not args.reason:
            raise CLIError("hold add requires --student-id, --office, --reason")
        url = build_url(args.base_url, f"/students/{args.student_id}/holds")
        try:
            data = request_with_token(
                "POST",
                url,
                token,
                json_data={"office": args.office, "reason": args.reason},
                timeout=args.timeout,
            )
        except HubError as exc:
            print(f"Hold add failed [{exc.code}]: {exc.message}", file=sys.stderr)
            return 1
        except CLIError as exc:
            print(f"Hold add failed: {exc}", file=sys.stderr)
            return 1
        print(f"Hold created: id={data.get('hold_id')} student={data.get('student_id')} office={data.get('office')}")
        return 0

    elif args.hold_action == "release":
        if not args.hold_id:
            raise CLIError("hold release requires --hold-id")
        url = build_url(args.base_url, f"/holds/{args.hold_id}/release")
        try:
            data = request_with_token("POST", url, token, timeout=args.timeout)
        except HubError as exc:
            print(f"Hold release failed [{exc.code}]: {exc.message}", file=sys.stderr)
            return 1
        except CLIError as exc:
            print(f"Hold release failed: {exc}", file=sys.stderr)
            return 1
        print(f"Hold released: id={data.get('hold_id')} student={data.get('student_id')}")
        return 0
    else:
        raise CLIError("hold action must be 'add' or 'release'")


def cmd_imports(args) -> int:
    """List recent import runs."""
    token = load_token()
    if not token:
        print("Not logged in. Run 'cli.py login' first.", file=sys.stderr)
        return 1

    url = build_url(args.base_url, "/imports")
    try:
        data = request_with_token("GET", url, token, params={"limit": args.limit}, timeout=args.timeout)
    except HubError as exc:
        print(f"Imports list failed [{exc.code}]: {exc.message}", file=sys.stderr)
        return 1
    except CLIError as exc:
        print(f"Imports list failed: {exc}", file=sys.stderr)
        return 1

    if args.format == "json":
        print(json.dumps(data, indent=2))
    else:
        print(f"Import runs (showing {data.get('count', 0)}):")
        for run in data.get("imports", []):
            print(
                f"  #{run.get('id')}: {run.get('source')} {run.get('file_name')} "
                f"[{run.get('status')}] {run.get('started_at')} -> {run.get('finished_at') or 'running'}"
                f" total={run.get('records_total')} accepted={run.get('records_accepted')} rejected={run.get('records_rejected')}"
            )
            if run.get("message"):
                print(f"    {run['message']}")
    return 0


def cmd_deadline(args) -> int:
    """Calculate a working-day deadline."""
    token = load_token()
    if not token:
        print("Not logged in. Run 'cli.py login' first.", file=sys.stderr)
        return 1

    if not args.start:
        raise CLIError("deadline requires --start YYYY-MM-DD")
    if args.days is None:
        raise CLIError("deadline requires --days N")

    url = build_url(args.base_url, "/deadline")
    try:
        data = request_with_token(
            "GET", url, token, params={"start": args.start, "days": args.days}, timeout=args.timeout
        )
    except HubError as exc:
        print(f"Deadline failed [{exc.code}]: {exc.message}", file=sys.stderr)
        return 1
    except CLIError as exc:
        print(f"Deadline failed: {exc}", file=sys.stderr)
        return 1

    if args.format == "json":
        print(json.dumps(data, indent=2))
    else:
        print(f"Start: {data.get('start')} + {data.get('working_days')} working day(s) = {data.get('deadline')}")
        if data.get("skipped"):
            print("Skipped:")
            for s in data["skipped"]:
                print(f"  {s['date']}: {s['reason']}")
        if data.get("warnings"):
            for w in data["warnings"]:
                print(f"WARNING: {w}")
    return 0


def cmd_sync(args) -> int:
    """Trigger Registrar sync."""
    token = load_token()
    if not token:
        print("Not logged in. Run 'cli.py login' first.", file=sys.stderr)
        return 1

    url = build_url(args.base_url, "/sync/registrar")
    try:
        data = request_with_token("POST", url, token, timeout=args.timeout)
    except HubError as exc:
        print(f"Sync failed [{exc.code}]: {exc.message}", file=sys.stderr)
        return 1
    except CLIError as exc:
        print(f"Sync failed: {exc}", file=sys.stderr)
        return 1

    if args.format == "json":
        print(json.dumps(data, indent=2))
    else:
        print(
            f"Registrar sync: total={data.get('total')} accepted={data.get('accepted')}"
            f" rejected={data.get('rejected')} LOA={data.get('loa')} (run #{data.get('run_id')})"
        )
    return 0


def cmd_export(args) -> int:
    """Export clearance or rejects."""
    token = load_token()
    if not token:
        print("Not logged in. Run 'cli.py login' first.", file=sys.stderr)
        return 1

    if args.export_type == "clearance":
        url = build_url(args.base_url, "/exports/clearance")
        params: dict[str, Any] = {"format": args.format}
        if args.overall:
            params["overall"] = args.overall
        if args.program:
            params["program"] = args.program
    elif args.export_type == "rejects":
        url = build_url(args.base_url, "/exports/rejects")
        params = {"format": args.format, "runs": args.runs}
    else:
        raise CLIError("export type must be 'clearance' or 'rejects'")

    # For CSV, we want the raw response; for JSON, we parse
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    try:
        resp = requests.get(url, headers=headers, params=params, timeout=args.timeout, stream=True)
    except requests.exceptions.Timeout:
        print(f"Export failed: request timed out after {args.timeout}s", file=sys.stderr)
        return 1
    except requests.exceptions.ConnectionError:
        print(f"Export failed: cannot connect to the Hub at {url}", file=sys.stderr)
        return 1
    except requests.exceptions.RequestException as exc:
        print(f"Export failed: {type(exc).__name__}", file=sys.stderr)
        return 1

    if resp.status_code >= 400:
        try:
            body = resp.json()
            if isinstance(body, dict) and isinstance(body.get("error"), dict):
                code = body["error"].get("code", f"HTTP_{resp.status_code}")
                message = body["error"].get("message", resp.text[:200])
            else:
                code, message = f"HTTP_{resp.status_code}", resp.text[:200]
        except ValueError:
            code, message = f"HTTP_{resp.status_code}", resp.text[:200]
        print(f"Export failed [{code}]: {message}", file=sys.stderr)
        return 1

    if args.out:
        # Save to file
        try:
            with open(args.out, "wb") as f:
                for chunk in resp.iter_content(chunk_size=8192):
                    f.write(chunk)
            print(f"Export saved to {args.out}")
        except OSError as exc:
            print(f"Export failed: cannot write {args.out}: {exc}", file=sys.stderr)
            return 1
    else:
        # Print to stdout
        content_type = resp.headers.get("Content-Type", "")
        if "text/csv" in content_type or args.format == "csv":
            # CSV: print raw text
            sys.stdout.buffer.write(resp.content)
        else:
            # JSON: pretty print
            try:
                print(json.dumps(resp.json(), indent=2))
            except ValueError:
                print(resp.text)
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level argument parser with subcommands."""
    parser = argparse.ArgumentParser(
        prog="cli.py",
        description="DNSC e-Clearance Hub CLI client (talks to the REST API over HTTP)",
    )
    parser.add_argument(
        "--base-url",
        default=os.environ.get("HUB_BASE_URL", DEFAULT_BASE_URL),
        help=f"Base URL of the Hub API (default: {DEFAULT_BASE_URL} or HUB_BASE_URL)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help=f"Request timeout in seconds (default: {DEFAULT_TIMEOUT})",
    )
    parser.add_argument(
        "--format",
        choices=("json", "text"),
        default="text",
        help="Output format for list/detail commands (default: text)",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    # login
    p_login = sub.add_parser("login", help="Log in and save token")
    p_login.add_argument("username", nargs="?", help="Username (prompted if omitted)")
    p_login.set_defaults(func=cmd_login)

    # logout
    p_logout = sub.add_parser("logout", help="Log out and delete token")
    p_logout.set_defaults(func=cmd_logout)

    # clearance
    p_clear = sub.add_parser("clearance", help="Show clearance for a student")
    p_clear.add_argument("student_id", help="Student ID (e.g., 2025-12345)")
    p_clear.set_defaults(func=cmd_clearance)

    # hold
    p_hold = sub.add_parser("hold", help="Add or release a hold (staff only)")
    p_hold.add_argument("hold_action", choices=("add", "release"), help="Action to perform")
    p_hold.add_argument("--student-id", help="Student ID (for 'add')")
    p_hold.add_argument("--office", choices=("registrar", "library", "accounting"), help="Office (for 'add')")
    p_hold.add_argument("--reason", help="Reason (for 'add')")
    p_hold.add_argument("--hold-id", type=int, help="Hold ID (for 'release')")
    p_hold.set_defaults(func=cmd_hold)

    # imports
    p_imports = sub.add_parser("imports", help="List recent import runs (staff only)")
    p_imports.add_argument("--limit", type=int, default=20, help="Max runs to show (1-100)")
    p_imports.set_defaults(func=cmd_imports)

    # deadline
    p_deadline = sub.add_parser("deadline", help="Calculate working-day deadline (skips weekends & PH holidays)")
    p_deadline.add_argument("--start", required=True, help="Start date YYYY-MM-DD")
    p_deadline.add_argument("--days", type=int, required=True, help="Working days to add (0-366)")
    p_deadline.set_defaults(func=cmd_deadline)

    # sync
    p_sync = sub.add_parser("sync", help="Trigger Registrar sync (staff only)")
    p_sync.set_defaults(func=cmd_sync)

    # export
    p_export = sub.add_parser("export", help="Export clearance report or reject log (staff only)")
    p_export.add_argument("export_type", choices=("clearance", "rejects"), help="What to export")
    p_export.add_argument("--format", choices=("json", "csv"), default="json", help="Export format")
    p_export.add_argument("--out", help="Output file path (default: stdout)")
    p_export.add_argument("--overall", choices=("CLEARED", "HOLD", "PENDING", "NOT_APPLICABLE_LOA"), help="Filter clearance by overall")
    p_export.add_argument("--program", choices=("AGRI", "CRIM", "EDMATH", "IS", "IT"), help="Filter clearance by program")
    p_export.add_argument("--runs", type=int, default=20, help="Number of import runs for rejects export (1-100)")
    p_export.set_defaults(func=cmd_export)

    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        return args.func(args)
    except CLIError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted", file=sys.stderr)
        return 130
    except Exception as exc:
        # Catch-all for unexpected errors (never show stack trace to user)
        print(f"Unexpected error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())