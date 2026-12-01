"""Throwaway: log in as staff on the REAL running Hub and preview both CSV exports.
Needs: python run_hub.py running in another terminal. Never prints the token or password."""
import getpass
import os

import requests

from hub import db  # noqa: F401  (importing hub loads .env, so HUB_PORT is available)

BASE = f"http://127.0.0.1:{os.environ.get('HUB_PORT', '8000')}/api/v1"

username = input("Staff username: ").strip()
password = getpass.getpass("Password (hidden): ")
r = requests.post(BASE + "/auth/login", json={"username": username, "password": password}, timeout=(3, 15))
print("login:", r.status_code)
if r.status_code != 200:
    raise SystemExit(1)
headers = {"Authorization": "Bearer " + r.json()["token"]}

for path in ("/exports/clearance?format=csv", "/exports/clearance?overall=HOLD&format=json",
             "/exports/rejects?format=csv"):
    r = requests.get(BASE + path, headers=headers, timeout=(3, 30))
    print("\n==", path, "->", r.status_code, r.headers.get("Content-Type"), r.headers.get("Content-Disposition", ""))
    print("\n".join(r.text.splitlines()[:6]))

requests.post(BASE + "/auth/logout", headers=headers, timeout=(3, 15))
print("\nlogged out")