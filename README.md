# DNSC e-Clearance Hub

Centralized clearance management system for Davao del Norte State College — Integrative Programming and Technologies (IT312) Final Project, 1st Semester SY 2026–2027.

**Status**: Complete — all core requirements implemented (Steps 1.1 through 6.2). Ready for demo and grading.

---

## Quick Links

| Document | Purpose |
|----------|---------|
| [SOLUTION_DESIGN.md](SOLUTION_DESIGN.md) | Full architecture, data model, API spec, security model, clearance rules, import pipeline, external integrations, CLI, testing, configuration, known limitations |
| [EMERGING_TECH.md](EMERGING_TECH.md) | Verifiable Credentials (W3C VC) + Decentralized Identifiers (DIDs) emerging technology component (R4) |
| [RATER_CHECKLIST.md](RATER_CHECKLIST.md) | 53-item validation checklist for technical demo assessment (R18) |
| [requirements.txt](requirements.txt) | Python dependencies |

---

## Overview

The DNSC e-Clearance Hub aggregates clearance status from three offices — **Registrar**, **Library**, and **Accounting** — into a single REST API. Students and staff query clearance status; staff place/release holds; office data enters through a secure, automated import pipeline that verifies file integrity and provenance.

### Core Principles

- **Single data path**: Clients reach data ONLY through the Hub REST API over HTTP. No direct SQLite access.
- **Single ingestion path**: Office files enter ONLY through the automated import pipeline with cryptographic manifest verification.
- **Security by default**: Parameterized queries, PBKDF2-HMAC-SHA256 password hashing, HMAC-SHA256 manifest signatures, SHA-256 file hashing, anti-replay nonces, student ID masking in all exports.
- **Auditability**: Every import run logged with counts; every rejected record stored with reasons and masked raw data; every hold placement/release attributed to staff user.
- **Standards compliance**: OpenAPI-compatible REST endpoints, RFC 7231 error format, ISO 8601 timestamps, UTF-8 encoding.

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                          DNSC e-Clearance Hub                                │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐  ┌──────────────────┐  │
│  │  Registrar  │  │  Library    │  │ Accounting  │  │  Holiday API     │  │
│  │  Mock API   │  │  XML files  │  │  CSV files  │  │  (Nager.Date)    │  │
│  └──────┬──────┘  └──────┬──────┘  └──────┬──────┘  └────────┬─────────┘  │
│         │                │                │                   │            │
│         ▼                ▼                ▼                   ▼            │
│  ┌─────────────────────────────────────────────────────────────────────┐  │
│  │                    AUTOMATED IMPORT PIPELINE                         │  │
│  │  Scan → Verify Manifest → Parse/Map → Write DB → Archive/Quarantine │  │
│  └─────────────────────────────────────────────────────────────────────┘  │
│                                 │                                          │
│                                 ▼                                          │
│  ┌─────────────────────────────────────────────────────────────────────┐  │
│  │                         SQLITE DATABASE                              │  │
│  │  students │ clearance │ holds │ users │ tokens │ nonces │ imports │  │
│  └─────────────────────────────────────────────────────────────────────┘  │
│                                 │                                          │
│                                 ▼                                          │
│  ┌─────────────────────────────────────────────────────────────────────┐  │
│  │                      FLASK REST API (11 endpoints)                   │  │
│  │  Auth │ Clearance │ Holds │ Imports │ Exports │ Deadline │ Sync     │  │
│  └─────────────────────────────────────────────────────────────────────┘  │
│                                 │                                          │
│         ┌───────────────────────┼───────────────────────┐                │
│         ▼                       ▼                       ▼                │
│  ┌─────────────┐        ┌─────────────┐        ┌─────────────┐         │
│  │   Student   │        │   Staff     │        │   CLI       │         │
│  │  (own data) │        │  (all data) │        │  (HTTP only)│         │
│  └─────────────┘        └─────────────┘        └─────────────┘         │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## Features Implemented

### REST API (11 endpoints)

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/v1/health` | — | Liveness/readiness |
| POST | `/api/v1/auth/login` | — | Issue Bearer token |
| POST | `/api/v1/auth/logout` | Bearer (student, staff) | Revoke token |
| GET | `/api/v1/students/<id>/clearance` | Bearer (student: own; staff: any) | Full clearance with offices + outstanding |
| POST | `/api/v1/students/<id>/holds` | Bearer (staff) | Add hold |
| POST | `/api/v1/holds/<id>/release` | Bearer (staff) | Release hold |
| GET | `/api/v1/imports` | Bearer (staff) | List recent import runs |
| GET | `/api/v1/exports/clearance` | Bearer (staff) | All students, masked IDs (JSON/CSV) |
| GET | `/api/v1/exports/rejects` | Bearer (staff) | Reject log (JSON/CSV) |
| GET | `/api/v1/deadline` | Bearer (student, staff) | Working-day calculator (skips weekends + PH holidays) |
| POST | `/api/v1/sync/registrar` | Bearer (staff) | Fetch Registrar masterlist, upsert |

### Security

- **Authentication**: PBKDF2-HMAC-SHA256 (600,000 iterations, 16-byte salt, 32-byte output)
- **Tokens**: 32-byte URL-safe, stored as HMAC-SHA256(HUB_SECRET_KEY, raw_token), 60-min TTL
- **Rate limiting**: 5 failures/user/5min, 20 failures/IP/5min — checked BEFORE PBKDF2
- **Authorization**: Role-based (student vs staff) with 401/403 error codes
- **Data integrity**: All SQL uses `?` placeholders; allow-list validation on all inputs; manifest verification (6 checks); XXE protection via `defusedxml`
- **Privacy**: Student IDs masked in all exports/logs (`2025-12345` → `2025-***45`)

### Clearance Rules

| Office | CLEARED When | HOLD When | PENDING When |
|--------|--------------|-----------|--------------|
| Registrar | Student record exists | — | — |
| Library | Imported row = CLEARED, or no row | Imported row = HOLD (books > 0 or fines > 0) | — |
| Accounting | Imported row = CLEARED (balance ≤ 0) | Imported row = HOLD (balance > 0) | No imported row |

**Overall Status (priority order)**:
1. Student status = LOA → `NOT_APPLICABLE_LOA`
2. Any office = HOLD → `HOLD`
3. Any office = PENDING → `PENDING`
4. Otherwise → `CLEARED`

### Import Pipeline

- **File patterns**: `library_export_YYYY-MM-DD.xml`, `accounting_balances_YYYY-MM-DD.csv`
- **Manifest required**: Each data file paired with `<filename>.manifest.json` (HMAC-SHA256 signed)
- **Verification**: 6 checks (structure, filename match, HMAC signature, SHA-256, nonce replay, record count)
- **Disposition**: SUCCESS → `archive/<stamp>/`; REJECTED_FILE → `archive/rejected/<stamp>/`; MANIFEST_MISSING → leave in drop folder
- **Logs**: `logs/import_<stamp>.log`, `logs/rejects_<stamp>.csv` (masked IDs)

### External Integrations

- **Registrar API** (R5): Paginated student fetch with retry on 503, exponential backoff, Retry-After respect
- **Holiday API** (R6): Nager.Date Philippines holidays with 24h memory cache, 5min degraded cache, disk cache, built-in fixed-date fallback (excludes Holy Week, Eid)

### CLI Client (`cli.py`) — R8

| Feature | Implementation |
|---------|----------------|
| Token storage | `~/.dnsc_hub_token` (mode 0600, outside repo) |
| Password input | `getpass.getpass()` — hidden prompt, never CLI arg |
| Commands | `login`, `logout`, `clearance <id>`, `hold add/release`, `imports`, `deadline`, `sync`, `export clearance/rejects` |
| Global options | `--base-url` (default `http://127.0.0.1:8000/api/v1` or `HUB_BASE_URL`), `--timeout` (default 10s), `--format` (json/text) |
| Export options | `--format` (json/csv), `--out` (file), filters (`--overall`, `--program`, `--runs`) |
| Error output | Shows API `code` + `message` only — no stack traces |
| Dependencies | `requests` only — **no `hub.db` imports** |

### Testing

| Test File | Coverage |
|-----------|----------|
| `check_step32.py` | Holidays client: fake session (Part A) + live Nager.Date (Part B) |
| `check_step61a.py` | CLI + API integration via Flask test client (9 test groups, no server needed) |
| `tests/test_clearance_hub.py` | 14 test classes, 40+ methods: mapping, APIs, SQL injection, tampered file/manifest, replay, wrong role/auth, LOA rule |

---

## Quick Start

### Prerequisites

- Python 3.11+
- Git

### Setup

```bash
# Clone and enter project
git clone <your-repo-url>
cd IntegProgFinals

# Create virtual environment
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# Linux/macOS/Git Bash:
source .venv/bin/activate

# Install dependencies
pip install -r requirements.txt

# Configure environment
cp .env.example .env
# Edit .env with your own keys (see Configuration below)
```

### Configuration

Required variables in `.env`:

| Variable | Description |
|----------|-------------|
| `HUB_SECRET_KEY` | Token HMAC key (generate with `python -c "import secrets; print(secrets.token_urlsafe(48))"`) |
| `HUB_HMAC_KEY` | Manifest signing key (generate similarly) |
| `REGISTRAR_API_KEY` | Key for mock Registrar API |
| `REGISTRAR_BASE_URL` | Registrar base URL (default `http://127.0.0.1:8001/api/v1`) |

Optional variables (defaults shown):

| Variable | Default | Description |
|----------|---------|-------------|
| `HUB_DB_PATH` | `data/hub.db` | SQLite database path |
| `HUB_PORT` | `8000` | Flask port |
| `HUB_TOKEN_TTL_MINUTES` | `60` | Token lifetime (1–1440) |
| `HOLIDAYS_BASE_URL` | `https://date.nager.at/api/v3` | Holiday API base |
| `HUB_DROP_DIR` | `drop_folder` | Import drop folder |
| `HUB_ARCHIVE_DIR` | `archive` | Import archive folder |
| `HUB_LOG_DIR` | `logs` | Import log folder |

### Initialize Database & Seed Demo Accounts

```bash
python -m hub.db
python -m hub.seed
```

Creates `data/hub.db` with demo accounts:
- **staff1** / staffpass123 (role: staff)
- **student1** / studentpass123 (role: student, student_id: 2025-12345)

### Run Services

**Terminal 1 — Mock Registrar API** (R5):
```bash
REGISTRAR_API_KEY=<your-key> python registrar_mock_api.py
# Runs on http://127.0.0.1:8001
```

**Terminal 2 — Hub REST API** (R7):
```bash
python -m hub.app
# Runs on http://127.0.0.1:8000
```

**Terminal 3 — CLI Client** (R8):
```bash
# Login
python cli.py login
# Username: staff1
# Password: (hidden prompt)

# Check clearance
python cli.py clearance 2025-12345

# List imports
python cli.py imports

# Calculate deadline
python cli.py deadline --start 2026-11-27 --days 3

# Export clearance report
python cli.py export clearance --format json --out clearance.json

# Export reject log
python cli.py export rejects --format csv --out rejects.csv

# Trigger Registrar sync (staff only)
python cli.py sync

# Add hold (staff only)
python cli.py hold add --student-id 2025-12345 --office library --reason "unreturned book"

# Release hold (staff only)
python cli.py hold release --hold-id 1

# Logout
python cli.py logout
```

### Run Import Pipeline (R1, R2)

Place test files in `drop_folder/` with matching `.manifest.json` files, then:

```bash
python automate_imports.py
```

---

## API Usage Examples

### Login (get token)

```bash
curl -X POST http://127.0.0.1:8000/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username": "staff1", "password": "staffpass123"}'
```

Response:
```json
{
  "token": "abc123...",
  "token_type": "Bearer",
  "expires_at": "2026-11-30T11:00:00+00:00",
  "role": "staff"
}
```

### Get Clearance (student or staff)

```bash
curl -H "Authorization: Bearer <token>" \
  http://127.0.0.1:8000/api/v1/students/2025-12345/clearance
```

### Add Hold (staff only)

```bash
curl -X POST http://127.0.0.1:8000/api/v1/students/2025-12345/holds \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{"office": "library", "reason": "unreturned book"}'
```

### Export Clearance (staff only)

```bash
# JSON
curl -H "Authorization: Bearer <token>" \
  "http://127.0.0.1:8000/api/v1/exports/clearance?format=json&overall=HOLD&program=IT"

# CSV (downloads file)
curl -H "Authorization: Bearer <token>" \
  "http://127.0.0.1:8000/api/v1/exports/clearance?format=csv" \
  -o clearance.csv
```

### Calculate Deadline

```bash
curl -H "Authorization: Bearer <token>" \
  "http://127.0.0.1:8000/api/v1/deadline?start=2026-11-27&days=3"
```

Response:
```json
{
  "start": "2026-11-27",
  "working_days": 3,
  "deadline": "2026-12-02",
  "skipped": [
    {"date": "2026-11-28", "reason": "Saturday"},
    {"date": "2026-11-29", "reason": "Sunday"},
    {"date": "2026-11-30", "reason": "holiday: Bonifacio Day"}
  ],
  "data_sources": ["live"],
  "warnings": []
}
```

---

## Project Structure

```
IntegProgFinals/
├── cli.py                      # CLI client (R8)
├── check_step32.py             # Holidays verification (R6)
├── check_step61a.py            # CLI+API integration test (R8)
├── automate_imports.py         # Drop-folder automation (R1)
├── verify_manifest.py          # Standalone manifest checker
├── registrar_mock_api.py       # Registrar mock (R5)
├── requirements.txt
├── .env.example
├── .env                        # (not committed)
├── SOLUTION_DESIGN.md          # Complete solution design (R3)
├── EMERGING_TECH.md            # Emerging tech: Verifiable Credentials (R4)
├── RATER_CHECKLIST.md          # 30-rater validation checklist (R18)
├── hub/
│   ├── __init__.py
│   ├── app.py                  # Flask API (11 endpoints)
│   ├── db.py                   # SQLite layer (parameterized)
│   ├── security.py             # PBKDF2, tokens, masking, manifests
│   ├── clearance.py            # Clearance rules (LOA, overall)
│   ├── registrar_sync.py       # Registrar sync logic
│   ├── reports.py              # CSV/JSON export builders
│   ├── ratelimit.py            # Login failure limiting
│   ├── seed.py                 # Seed demo accounts
│   └── importers/
│       ├── writer.py           # Import orchestration
│       ├── library_importer.py
│       ├── accounting_importer.py
│       └── common.py
├── clients/
│   ├── __init__.py
│   ├── registrar_client.py     # Registrar API client (R5)
│   └── holidays_client.py      # Nager.Date + deadline (R6)
├── importers/
│   └── __init__.py
├── tests/
│   ├── __init__.py
│   └── test_clearance_hub.py   # unittest suite (R17)
├── data/                       # SQLite, holiday cache
├── drop_folder/                # Import input (gitignored)
├── archive/                    # Import archive (gitignored)
└── logs/                       # Import logs (gitignored)
```

---

## Running Tests

```bash
# All unit tests
python -m pytest tests/test_clearance_hub.py -v

# Holidays client (fake session)
python check_step32.py

# Holidays client (live Nager.Date)
python check_step32.py --live

# CLI + API integration (Flask test client, no server needed)
python check_step61a.py
```

Expected results:
- `check_step32.py`: "ALL CHECKS PASSED" for both parts
- `check_step61a.py`: 9 test groups passed
- `pytest tests/test_clearance_hub.py -v`: 40+ tests passed

---

## Grading Alignment (100 pts)

| Area | Requirements | Points |
|------|-------------|--------|
| Automation | R1, R2 | 8 |
| Solution Design | R3 | 12 |
| Emerging Tech | R4 | 12 |
| External APIs | R5, R6 | 10 |
| REST API & Client | R7, R8 | 15 |
| Mapping / Reject Log / Exports | R9, R10 | 15 |
| Security | R11–R16 | 20 |
| Testing & Docs | R17, R18 | 10 |
| Demo | — | 10 |
| **Total** | | **100** |

---

## Known Limitations (Documented)

| ID | Limitation | Rationale |
|----|------------|-----------|
| D72 | Older export imported after newer not blocked | Chronological import order assumed; file timestamps not compared |
| D115 | Holiday cache not thread-locked | Single-process Flask dev server; acceptable for scope |
| D116 | Sync doesn't record which staff user ran it | Audit via import_runs sufficient; staff ID not stored in sync summary |
| D125 | Log reject report vs API export CSV differ slightly | Both mask IDs; minor column differences due to different code paths |

See [SOLUTION_DESIGN.md](SOLUTION_DESIGN.md#known-limitations-documented) for full details.

---

## Security Notes

- **Never commit `.env`** — it's in `.gitignore`
- Generate fresh keys for `HUB_SECRET_KEY` and `HUB_HMAC_KEY`
- The starter `verify_manifest.py` uses a demo key (`STARTER_HMAC_KEY=it312-starter-demo-key-change-me`) — **do not use in production**
- All passwords hashed with PBKDF2-HMAC-SHA256 (600k iterations)
- Tokens stored as HMAC-SHA256, never raw
- Student IDs masked in all exports and logs

---

## License

Academic project for IT312 (Integrative Programming and Technologies) at Davao del Norte State College, 1st Semester SY 2026–2027. All data is synthetic — no real student records.