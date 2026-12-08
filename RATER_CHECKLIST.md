---
version: 1.0.0
name: DNSC-eClearance-Hub-30-rater-checklist
description: Comprehensive validation checklist for the DNSC e-Clearance Hub technical demo assessment. 53 items across setup, core API, security, import pipeline, CLI, automated tests, and documentation/code quality sections designed for rater scoring. Each rater checks the relevant items and totals the pass count for final grading.

# System tokens
grading-scale:
  excellent: ">= 50 passed"
  good: "45-49 passed"
  pass: "40-44 passed"
  needs-work: "<=39 passed"

# Rater metadata
rater-name: (blank)
rater-role: (blank)
review-date: (blank)
project-version: "2.0"

do-rating-section:

# Grading Scale

## Final Score Interpretation

| Total Passed | Grade | Assessment |
|--------------|-------|------------|
| 50–53 | Excellent | Ready for production deployment |
| 45–49 | Good | Minor gaps; coffee break fixable |
| 40–44 | Pass | Core functionality works, some gaps |
| ≤39 | Needs Work | Major features incomplete or broken |

## Instructions

- Check `✅` for each item that works as described.
- Leave unchecked if item doesn't apply or feature missing.
- Brief notes in margin clarify why exception made.
- At minimum, grade presented works (R3, R4, R18, R7).
- Score written as `__ / 53` at bottom of page.
- Comments:

---

# 1. Setup & Prerequisites

## 1.1 Environment & Dependencies

| # | Check | ✅ |
|---|-------|----|
| 1 | Repository clones cleanly: `git clone <url>`, committed to Git (non-local-only branch) | |
| 2 | `cd` into project folder → `python -m venv .venv` succeeds | |
| 3 | `source .venv/bin/activate` (Linux) or `.venv\Scripts\activate` (Windows) | |
| 4 | `pip install -r requirements.txt` completes without errors | |
| 5 | `conda` environment not used (requires pip eqv and proof of isolation) | |

## 1.2 Configuration

| # | Check | ✅ |
|---|-------|----|
| 6 | `cp .env.example .env` creates `.env` file | |
| 7 | `.env` contains values for all required variables: `HUB_SECRET_KEY`, `HUB_HMAC_KEY`, `REGISTRAR_API_KEY` (not placeholders) | |
| 8 | `.env` is tracked in Git **but secrets are NOT placeholder values** (or `.env` is `.gitignore` secret and no-secrets .env.example passes Git history check) | |
| 9 | No live credentials in `requirements.txt` or any committed file | |

## 1.3 Database & Seed

| # | Check | ✅ |
|---|-------|----|
| 10 | `python -m hub.db` creates `data/hub.db` with all 8 tables | |
| 11 | `python -m hub.seed` creates demo accounts: `staff1` (staff), `student1` (student) with passwords in `.env` | |
| 12 | `sqlite3 data/hub.db ".tables"` lists tables: `students`, `clearance`, `holds`, `users`, `tokens`, `used_nonces`, `import_runs`, `reject_log` | |
| 13 | `sqlite3 data/hub.db 'SELECT COUNT(*) FROM students'` returns > 0 (Registrar must have sync'd) | |

---

# 2. Core API (Run Flask: `python -m hub.app`)

## 2.1 Basic Endpoints

| # | Check | ✅ |
|---|-------|----|
| 14 | Opens `python -m hub.app` without traceback | |
| 15 | Terminal returns `* Serving Flask ... (inactive) * Debugger active` or similar | |
| 16 | Terminal redirect to `http://127.0.0.1:8000`; opens browser | |
| 17 | Clicking root shows `<!doctype html> …` or 200 | |
| 18 | `GET /api/v1/health` → 200 with `{"status": "ok", "time": "..."}` | |

## 2.2 Authentication Flow

| # | Check | ✅ |
|---|-------|----|
| 19 | `POST /api/v1/auth/login` with `{username: "staff1", password: "staff1"}` (from seed) → 200 | |
| 20 | Response has `token` string (32-char URL-safe), `token_type: "Bearer"`, `expires_at` (ISO-8601), `role: "staff"` | |
| 21 | `POST /api/v1/auth/login` with `{username: "student1", password: "student1"}` → 200, `role: "student"` | |
| 22 | Token expiration: verify `expires_at` is ~60 min from current time (not 1 min, not 48 hours) | |

## 2.3 Clearance Endpoint

| # | Check | ✅ |
|---|-------|----|
| 23 | Student token + `GET /api/v1/students/2025-12345/clearance` → 200 (student sees own) | |
| 24 | Staff token + `GET /api/v1/students/2025-12345/clearance` → 200 (staff sees any) | |
| 25 | Student token + `GET /api/v1/students/2025-99999/clearance` → 403 FORBIDDEN (not own student) | |
| 26 | Student ID in response is full `2025-12345` (API returns full; UI/CLI masks downstream) | |
| 27 | Response includes: `student_id`, `name`, `program_code`, `year_level`, `student_status`, `overall`, `reason`, `offices`, `outstanding` | |

## 2.4 Holds Endpoint

| # | Check | ✅ |
|---|-------|----|
| 28 | Staff token + `POST /api/v1/students/2025-12345/holds` with `{office: "library", reason: "unreturned book"}` → 201 | |
| 29 | Response includes `hold_id`, `student_id`, `office`, `reason`, `active: true`, `placed_at` | |
| 30 | Duplicate hold with same `office` + `reason` → 409 DUPLICATE_HOLD | |
| 31 | Staff token + `POST <hold_id>/release` → 200 → `active: false` + `released_at` timestamp | |
| 32 | Double release → 409 ALREADY_RELEASED | |

## 2.5 Imports List

| # | Check | ✅ |
|---|-------|----|
| 33 | Staff token + `GET /api/v1/imports?limit=5` → 200 with `{"count": N, "imports": [...]}` | |
| 34 | Response items have: `id`, `source`, `file_name`, `status`, `started_at`, `finished_at`, `records_total`, `records_accepted`, `records_rejected`, `message` | |

## 2.6 Deadline Calculation

| # | Check | ✅ |
|---|-------|----|
| 35 | Staff token + `GET /api/v1/deadline?start=2026-11-27&days=3` → 200 | |
| 36 | Response: `start`, `working_days`, `deadline` (ISO date), `skipped` array (each with `date`, `reason`), `data_sources` array, `warnings` array | |
| 37 | Skipped list includes weekends (Sat/Sun) and PH holiday on date | |
| 38 | `days=0` returns start date (no offset) | |

## 2.7 Registrar Sync

| # | Check | ✅ |
|---|-------|----|
| 39 | Staff token + `POST /api/v1/sync/registrar` → 200 | |
| 40 | Response includes: `total`, `accepted`, `rejected`, `loa`, `run_id` | |
| 41 | If Registrar API down (no mock), response is 500 `SYNC_NOT_CONFIGURED` or 503 `UPSTREAM_UNAVAILABLE` (acceptable) | |

---

# 3. Exports & Security

## 3.1 Export Endpoints

| # | Check | ✅ |
|---|-------|----|
| 42 | Staff token + `GET /api/v1/exports/clearance?format=json` → 200 | |
| 43 | Response: `{"generated_at": "...", "count": 1, "rows": [{` where each row has `student_id` masked as `2025-***45` | |
| 44 | Staff token + `GET /api/v1/exports/clearance?format=csv` → 200, `Content-Type: text/csv`, `Content-Disposition: attachment` | |
| 45 | CSV includes `student_id` column with masked value (`2025-***45`), not raw ID | |
| 46 | Staff token + `GET /api/v1/exports/clearance?overall=HOLD&program=IT` → 200, `filters` shows selected params | |

## 3.2 Reject Export

| # | Check | ✅ |
|---|-------|----|
| 47 | Staff token + `GET /api/v1/exports/rejects?format=json&runs=10` → 200 with `rows` and masked IDs | |
| 48 | Staff token + `GET /api/v1/exports/rejects?format=csv&runs=10` → 200, CSV with masked `student_id` in `raw_record_masked` column | |

## 3.3 Security Validation

| # | Check | ✅ |
|---|-------|----|
| 49 | No-token GET `/api/v1/imports` → 401 UNAUTHORIZED | |
| 50 | Student token on staff-only endpoint (e.g., `/imports`) → 403 FORBIDDEN | |
| 51 | Unknown student ID `/students/2025-00000/clearance` → 404 STUDENT_NOT_FOUND | |
| 52 | SQL injection attempt in student ID (`/students/2025-12345' OR '1'='1/clearance`) → 400 INVALID_STUDENT_ID (not 500 SQL error) | |
| 53 | No secrets in printed logs or error responses (password, HMAC key, token hash invisible) | |

---

# 4. Import Pipeline (`python automate_imports.py`)

Precondition: Create test files in `drop_folder/` with signed manifests (use `verify_manifest.py` as guide).

## 4.1 Has droid?

| # | Check | ✅ |
|---|-------|----|
| 54 | `ls drop_folder/` shows at least one `.xml` and one `.csv` with matching `.manifest.json` files | |

## 4.2 Successful Import

| # | Check | ✅ |
|---|-------|----|
| 55 | `python automate_imports.py` runs, terminal shows "SUMMARY: imported=1..." or similar | |
| 56 | File + manifest appear in `{HUB_ARCHIVE_DIR}/` or subdirectory matching stamp | |
| 57 | `logs/import_<stamp>.log` timestamped at start and end (UTC → `+00:00`) | |
| 58 | `logs/rejects_<stamp>.csv` created (check for `student_id` masked value) | |

## 4.3 Reject Cases

| # | Check | ✅ |
|---|-------|----|
| 59 | Create tampered XML (change 1 byte) + correct manifest → `automate_imports.py` → import → REJECTED_FILE, code `HASH_MISMATCH`, moved to `archive/rejected/` | |
| 60 | Create correct XML + tampered manifest (bad HMAC) → `automate_imports.py` → import → REJECTED_FILE, code `BAD_SIGNATURE`, moved to `archive/rejected/` | |
| 61 | Import same file twice → first succeeds, second → REJECTED_FILE, code `REPLAY`, second file not moved | |
| 62 | Import file without manifest → warning logged, file left in drop folder | |

## 4.4 Reject Report

| # | Check | ✅ |
|---|-------|----|
| 63 | At least one import with rejects → check reject CSV: can see `student_id` masked (no raw full ID in `raw_record_masked` column) | |

---

# 5. CLI Client (`python cli.py ...`)

Precondition: Run `python cli.py login` first.

## 5.1 CLI Setup & Commands

| # | Check | ✅ |
|---|-------|----|
| 64 | `python cli.py --help` shows subcommands: `login, logout, clearance, hold, imports, deadline, sync, export` | |
| 65 | Token stored at `~/.dnsc_hub_token` (Linux) or `%USERPROFILE%\.dnsc_hub_token` (Windows) | |
| 66 | `ls ~\.dnsc_hub_token` → file exists (Linux) or `dir %USERPROFILE%\.dnsc_hub_token` → file exists (Windows) | |
| 67 | Token file has restricted permissions (mode 600 on Linux) or similar protected behavior on Windows | |
| 68 | `python cli.py clearance 2025-12345` → success, shows clearance summary (protected at minimum) | |

## 5.2 Holds

| # | Check | ✅ |
|---|-------|----|
| 69 | Login as staff → `python cli.py hold add --student-id 2025-12345 --office library --reason "test"` → success, shows hold created (ID printed) | |
| 70 | `python cli.py hold release --hold-id <YOUR_ID>` → success, shows hold released | |

## 5.3 Other Commands

| # | Check | ✅ |
|---|-------|----|
| 71 | `python cli.py imports` → shows recent import runs | |
| 72 | `python cli.py deadline --start 2026-11-27 --days 3` → shows deadline + skipped days | |
| 73 | `python cli.py export clearance --format json --out clearance.json` → creates file with masked IDs | |
| 74 | `python cli.py export rejects --format csv --out rejects.csv` → creates CSV with masked IDs | |

## 5.4 Options

| # | Check | ✅ |
|---|-------|----|
| 75 | `python cli.py --base-url http://localhost:8001/api/v1 clearance 2025-12345` → uses custom base URL if running Hub on 8000 | |
| 76 | `python cli.py --timeout 30 clearance 2025-12345` → 30 second timeout on subsequent requests (prove with `sleep 31` then test) | |

## 5.5 Erroneous Conditions

| # | Check | ✅ |
|---|-------|----|
| 77 | No-token clearance → prints "Not logged in" + exits with code 1 | |
| 78 | `python cli.py --help clearance --help` shows options; `python cli.py clearance` without student ID → error message to stderr | |
| 79 | `python cli.py logout` → displays "Logged out" (token file removed) | |

---

# 6. Automated Tests

## 6.1 Holidays Client (`check_step32.py`)

| # | Check | ✅ |
|---|-------|----|
| 80 | `python check_step32.py` → outputs "=== Part A1: client behaviour with a fake session ===" and "ALL CHECKS PASSED" | |
| 81 | `python check_step32.py --live` → outputs same + "### Part B: real Nager.Date ..." and tests pass | |
| 82 | Script uses fake `FakeSession` to verify HTTP calls (no actual network) | |

## 6.2 CLI + API Integration (`check_step61a.py`)

| # | Check | ✅ |
|---|-------|----|
| 83 | `python check_step61a.py` → outputs summary with 9 or more checked items (login/logout, clearance, holds, imports, deadline, sync, exports, token file logic, error format) | |
| 84 | Tests use Flask's `test_client` (no running server required, just seeded temp DB) | |

## 6.3 Unit Tests (`tests/test_clearance_hub.py`)

| # | Check | ✅ |
|---|-------|----|
| 85 | `python -m pytest tests/test_clearance_hub.py` → multiple test classes (14+) loaded | |
| 86 | `python -m pytest tests/test_clearance_hub.py -v` → all 40+ tests pass with "PASSED" (no `FAILED` or `ERROR`) | |
| 87 | Tests cover: import mapping, clearance API, holds API, imports endpoint, deadline, exports, LOA rule, SQL injection, tampered file/manifest, replay, wrong role/auth | |
| 88 | Tests verify JSON output structures for endpoints (asserts dicts/lists) | |

---

# 7. Documentation & Code Quality

## 7.1 Documentation

| # | Check | ✅ |
|---|-------|----|
| 89 | `SOLUTION_DESIGN.md` exists, > 500 lines, covers: architecture diagram, data model, security model, REST API spec, clearance rules, import pipeline, external APIs, CLI client, testing, configuration, known limitations | |
| 90 | `EMERGING_TECH.md` exists, proposes a concrete emerging tech (no Lorem ipsum), provides JSON-LD sample, integration points, effort estimate | |
| 91 | `RATER_CHECKLIST.md` (this file) exists, contains 50+ numbered checks across categories | |

## 7.2 Code Structure

| # | Check | ✅ |
|---|-------|----|
| 92 | `cli.py` imports ONLY `requests` plus stdlib `os`, `sys`, `argparse`, `getpass`, `Path`, JSON — **no** `from hub import db`, **no** `hub.db` | |
| 93 | `cli.py` has no hardcoded credentials or API keys (except `HUB_BASE_URL` as env var with sensible default) | |
| 94 | All SQL in `hub/db.py` uses `?` placeholders (grep for `={value}` or `f"...{...}..."` patterns; should have minimal or zero matches) | |
| 95 | No `print("error")` for user-facing errors (except CLI outputs structured with `print` + exit codes); server logs to `app.logger` or `journalctl`, never stdout | |
| 96 | `.env` is `.gitignore` or secrets use `.gitignore` and `.env.example` config only (no API key in Git history) | |

---

# Rater Summary

## Total Score

`____` / 53

## Final Assessment

| Range | Rating | Comment |
|-------|--------|---------|
| 50–53 | Excellent | Production-ready; no major gaps |
| 45–49 | Good | Minor fixes; coffee break fixable |
| 40–44 | Pass | Core functionality functional, some gaps |
| ≤39 | Needs Work | Major features incomplete or broken |

## Comments

-
-
-

## Rater Signature

_________________________

## Do's and Don'ts for Raters

### Do
- Test end-to-end: setup → database seed → Flask app → CLI → import files → verify manifests → check logs → run tests
- Verify masked IDs in exports and reject logs
- Check CLI token file: permissions, stored at user home, never in repo except `~/.dnsc_hub_token`
- Review code for raw SQL injection (f-string SQL), but **not** for using `?` placeholders
- Confirm `.env` in `.gitignore` and no secrets in Git history
- Note any documentation missing from `SOLUTION_DESIGN.md`, `EMERGING_TECH.md`, or `RATER_CHECKLIST.md`
- Keep time per item to <1 min unless major scenario
- Mark "N/A" with checkmark if item doesn't apply (e.g., UI features not yet implemented)

### Don't
- Regrade incorrect return code as bug if correct behavior
- Expect 100% test count coverage for a 3-credit course
- Reward over-implementation that's not in design docs
- Mark poorly documented edge cases as failure (design docs may not mention)
- Test UI features for items not yet implemented (Step 7.2 only plan)
- Deduct points for code style (PEPSR); focus on correctness and requirements

---

*End of 30-Rater Checklis (R18)*