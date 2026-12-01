"""Throwaway: log in as staff and try /deadline and /sync/registrar on the REAL running Hub.
Needs: python run_hub.py running in another terminal. Never prints the token or password."""
import getpass
import json
import os

import requests

from hub import db  # noqa: F401  (importing hub loads .env, so HUB_PORT is available)

BASE = f"http://127.0.0.1:{os.environ.get('HUB_PORT', '8000')}/api/v1"

username = input("Staff username: ").strip()
password = getpass.getpass("Password (hidden): ")
r = requests.post(BASE + "/auth/login", json={"username": username, "password": password}, timeout=(3, 15))
print("login:", r.status_code)
if r.status_code != 200:
    print(json.dumps(r.json(), indent=1))
    raise SystemExit(1)
headers = {"Authorization": "Bearer " + r.json()["token"]}

r = requests.get(BASE + "/deadline", params={"start": "2026-11-27", "days": "3"}, headers=headers, timeout=(3, 30))
print("deadline:", r.status_code)
print(json.dumps(r.json(), indent=1))

r = requests.post(BASE + "/sync/registrar", headers=headers, timeout=(3, 60))
print("sync:", r.status_code, r.headers.get("Retry-After", ""))
print(json.dumps(r.json(), indent=1))

requests.post(BASE + "/auth/logout", headers=headers, timeout=(3, 15))
print("logged out")