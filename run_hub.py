"""Start the Hub REST API on this computer only (R7, R13).

Usage (venv active):  python run_hub.py
Uses the Flask development server: fine for coursework and the live demo,
not for production.
"""
import os
import sys

from hub.app import create_app   # importing hub also loads .env


def main():
    raw_port = os.environ.get("HUB_PORT", "8000")
    try:
        port = int(raw_port)
    except ValueError:
        port = 0
    if not 1024 <= port <= 65535:
        print("HUB_PORT must be a number between 1024 and 65535.")
        return 2
    try:
        app = create_app()
    except (RuntimeError, ValueError) as exc:
        print("Cannot start:", exc)
        return 2
    print(f"Hub API on http://127.0.0.1:{port}/api/v1  (Ctrl+C to stop)")
    app.run(host="127.0.0.1", port=port, debug=False, use_reloader=False, threaded=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())