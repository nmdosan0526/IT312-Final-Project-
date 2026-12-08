---
version: 1.0.0
name: DNSC-eClearance-Hub-solution-design
description: The DNSC e-Clearance Hub centralizes clearance checks from Registrar, Library, and Accounting into a single REST API. Students and staff query clearance status; staff place/release holds; office data enters through a secure, automated import pipeline that verifies file integrity and provenance. Architecture: Flask REST API + SQLite + automated importers + CLI client. Security: PBKDF2-HMAC-SHA256 auth, HMAC-SHA256 manifest verification, SHA-256 file hashing, anti-replay nonces, parameterized SQL, student ID masking.

# System tokens
base-url: "http://127.0.0.1:8000/api/v1"
db-path: "data/hub.db"
token-ttl-minutes: 60
pbkdf2-iterations: 600000
salt-bytes: 16
hash-bytes: 32
max-body-bytes: 16384
login-window-seconds: 300
login-max-failures-user: 5
login-max-failures-ip: 20
imports-default-limit: 20
imports-max-limit: 100
max-hold-reason-length: 200
min-hold-reason-length: 3
deadline-max-working-days: 366
registrar-page-size: 20
registrar-max-pages: 100
registrar-connect-timeout: 3.0
registrar-read-timeout: 10.0
registrar-max-attempts: 4
holidays-live-ttl: 86400
holidays-degraded-ttl: 300
manifest-max-bytes: 65536
data-max-bytes: 10485760

# Roles
roles:
  - student
  - staff

# Programs
programs:
  - AGRI
  - CRIM
  - EDMATH
  - IS
  - IT

# Student statuses
student-statuses:
  - ENROLLED
  - LOA

# Offices
offices:
  - registrar
  - library
  - accounting

# Clearance values
clearance-values:
  - CLEARED
  - HOLD
  - PENDING
  - NOT_APPLICABLE_LOA

# Overall values
overall-values:
  - CLEARED
  - HOLD
  - PENDING
  - NOT_APPLICABLE_LOA

# Export formats
export-formats:
  - json
  - csv

# Source types
source-types:
  - library
  - accounting
  - registrar

# Manifest
manifest-suffix: ".manifest.json"
manifest-required-keys:
  - file
  - source
  - sha256
  - record_count
  - created_at
  - nonce
  - signature

# Colors (adapted for technical docs - status colors)
colors:
  canvas: "#0d1117"
  canvas-elevated: "#161b22"
  canvas-light: "#ffffff"
  surface-card: "#161b22"
  surface-border: "#30363d"
  primary: "#da291c"
  primary-hover: "#b01e0a"
  success: "#3fb950"
  warning: "#d29922"
  danger: "#f85149"
  info: "#58a6ff"
  text-primary: "#e6edf3"
  text-secondary: "#8b949e"
  text-muted: "#6e7681"
  text-on-primary: "#ffffff"
  border-subtle: "#30363d"
  border-muted: "#21262d"

# Typography (monospace for technical content)
typography:
  heading-1:
    fontFamily: "'JetBrains Mono', 'Fira Code', monospace"
    fontSize: 28px
    fontWeight: 600
    lineHeight: 1.2
    letterSpacing: -0.5px
  heading-2:
    fontFamily: "'JetBrains Mono', 'Fira Code', monospace"
    fontSize: 22px
    fontWeight: 600
    lineHeight: 1.3
    letterSpacing: -0.3px
  heading-3:
    fontFamily: "'JetBrains Mono', 'Fira Code', monospace"
    fontSize: 18px
    fontWeight: 600
    lineHeight: 1.4
    letterSpacing: 0
  body-md:
    fontFamily: "'JetBrains Mono', 'Fira Code', monospace"
    fontSize: 14px
    fontWeight: 400
    lineHeight: 1.6
    letterSpacing: 0
  body-sm:
    fontFamily: "'JetBrains Mono', 'Fira Code', monospace"
    fontSize: 13px
    fontWeight: 400
    lineHeight: 1.5
    letterSpacing: 0
  code-inline:
    fontFamily: "'JetBrains Mono', 'Fira Code', monospace"
    fontSize: 13px
    fontWeight: 400
    lineHeight: 1.5
  code-block:
    fontFamily: "'JetBrains Mono', 'Fira Code', monospace"
    fontSize: 12px
    fontWeight: 400
    lineHeight: 1.5
  label:
    fontFamily: "'JetBrains Mono', 'Fira Code', monospace"
    fontSize: 11px
    fontWeight: 600
    lineHeight: 1.4
    letterSpacing: 0.8px
    textTransform: uppercase

# Spacing (8px base)
spacing:
  xxxs: 4px
  xxs: 8px
  xs: 16px
  sm: 24px
  md: 32px
  lg: 48px
  xl: 64px
  xxl: 96px
  super: 128px

# Border radius
rounded:
  none: 0px
  sm: 4px
  md: 6px
  lg: 8px
  full: 9999px

# Components
components:
  endpoint-card:
    backgroundColor: "{colors.canvas-elevated}"
    borderColor: "{colors.surface-border}"
    borderWidth: 1px
    borderStyle: solid
    rounded: "{rounded.md}"
    padding: "{spacing.md}"
  status-badge:
    rounded: "{rounded.full}"
    padding: "2px 8px"
    typography: "{typography.label}"
  table:
    backgroundColor: "{colors.canvas}"
    borderColor: "{colors.surface-border}"
    headerBackground: "{colors.canvas-elevated}"
    rowHover: "{colors.surface-card}"
  code-block:
    backgroundColor: "#0d1117"
    borderColor: "{colors.surface-border}"
    rounded: "{rounded.md}"
    padding: "{spacing.md}"
  input:
    backgroundColor: "{colors.canvas}"
    borderColor: "{colors.surface-border}"
    color: "{colors.text-primary}"
    rounded: "{rounded.sm}"
    padding: "8px 12px"
    height: 36px
  button-primary:
    backgroundColor: "{colors.primary}"
    color: "{colors.text-on-primary}"
    rounded: "{rounded.sm}"
    padding: "10px 20px"
    height: 40px
    typography: "{typography.label}"
  card:
    backgroundColor: "{colors.canvas-elevated}"
    borderColor: "{colors.surface-border}"
    borderWidth: 1px
    borderStyle: solid
    rounded: "{rounded.md}"
    padding: "{spacing.md}"
---

## Overview

The DNSC e-Clearance Hub is a centralized clearance management system for Davao del Norte State College. It aggregates clearance status from three offices — **Registrar**, **Library**, and **Accounting** — into a single source of truth accessible via a REST API. The system enforces strict security, data integrity, and auditability at every layer.

### Core Principles

- **Single data path**: Clients reach data ONLY through the Hub REST API over HTTP. No direct SQLite access.
- **Single ingestion path**: Office files enter ONLY through the automated import pipeline with cryptographic manifest verification.
- **Security by default**: Parameterized queries, PBKDF2-HMAC-SHA256 password hashing, HMAC-SHA256 manifest signatures, SHA-256 file hashing, anti-replay nonces, student ID masking in all exports.
- **Auditability**: Every import run logged with counts; every rejected record stored with reasons and masked raw data; every hold placement/release attributed to staff user.
- **Standards compliance**: OpenAPI-compatible REST endpoints, RFC 7231 error format, ISO 8601 timestamps, UTF-8 encoding.

### System Boundaries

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

## Data Model

### Tables

| Table | Primary Key | Purpose |
|-------|-------------|---------|
| `students` | `student_id` (TEXT, `NNNN-NNNNN`) | Registrar masterlist — program, year, status (ENROLLED/LOA) |
| `clearance` | (`student_id`, `office`) | Per-office clearance: status (CLEARED/HOLD), books, fines, balance, reason, source file |
| `holds` | `id` (INTEGER AUTOINCREMENT) | Staff-placed manual holds with soft release audit trail |
| `users` | `id` (INTEGER AUTOINCREMENT) | Authentication: username, PBKDF2 hash, role (student/staff), student_id FK |
| `tokens` | `token_hash` (TEXT, HMAC-SHA256) | Bearer tokens with expiry, linked to user |
| `used_nonces` | `nonce` (TEXT) | Anti-replay: source, filename, used_at |
| `import_runs` | `id` (INTEGER AUTOINCREMENT) | Audit trail: source, file, status, counts, message |
| `reject_log` | `id` (INTEGER AUTOINCREMENT) | Rejected records: import_run_id, source, record_ref, reasons (JSON), raw_record (JSON) |

### Key Constraints

- `student_id` format: `NNNN-NNNNN` (4 digits, hyphen, 5 digits) — enforced by CHECK constraint
- `program_code` ∈ {AGRI, CRIM, EDMATH, IS, IT}
- `status` ∈ {ENROLLED, LOA}
- `office` ∈ {registrar, library, accounting}
- `clearance.status` ∈ {CLEARED, HOLD}
- `role` ∈ {student, staff}
- `student_id` required for student role (FK to students)

---

## Security Model

### Authentication (R12)

| Mechanism | Specification |
|-----------|---------------|
| Password hashing | PBKDF2-HMAC-SHA256, 600,000 iterations, 16-byte salt, 32-byte output |
| Token format | 32-byte URL-safe (`secrets.token_urlsafe(32)`) |
| Token storage | HMAC-SHA256(HUB_SECRET_KEY, raw_token) — never raw |
| Token TTL | 60 minutes default (configurable via `HUB_TOKEN_TTL_MINUTES`, 1–1440 min) |
| Login rate limiting | 5 failures/user/5min, 20 failures/IP/5min — checked BEFORE PBKDF2 |
| Token revocation | DELETE from tokens table on logout |

### Authorization

| Role | Can Access |
|------|------------|
| `student` | Own clearance only (`/students/<own_id>/clearance`, `/deadline`) |
| `staff` | All student clearance, holds CRUD, imports list, exports, deadline, registrar sync |

**Error codes:**
- `401 UNAUTHORIZED` — missing, malformed, invalid, or expired token
- `403 FORBIDDEN` — valid token but role not permitted for endpoint

### Data Integrity (R11, R13, R14, R15)

| Layer | Protection |
|-------|------------|
| SQL | All queries use `?` placeholders; table/column names fixed in `db.py` |
| Input validation | Allow-list regex for student IDs, usernames, query params; unknown fields/params rejected |
| Manifest verification | 6 checks: (1) JSON structure + required keys, (2) filename match, (3) HMAC-SHA256 signature, (4) SHA-256 of raw bytes, (5) nonce not used, (6) record count after parse |
| Anti-replay | Nonce recorded in `used_nonces` inside import transaction; duplicate → `REPLAY` reject |
| XXE protection | Library XML parsed with `defusedxml` — blocks entity declarations, external refs |

### Privacy (R16)

Student IDs masked in **all** exports, logs, and reject reports:
- Format: `2025-12345` → `2025-***45`
- Applied via `security.mask_student_id()` and `security.mask_ids_in_text()`
- Full IDs only returned to owning student or staff via `/students/<id>/clearance`

---

## REST API Specification

**Base Path**: `/api/v1`

### Endpoints

| Method | Path | Auth | Description | Query Params | Request Body |
|--------|------|------|-------------|--------------|--------------|
| GET | `/health` | — | Liveness/readiness | — | — |
| POST | `/auth/login` | — | Issue token | — | `{username, password}` |
| POST | `/auth/logout` | Bearer (student, staff) | Revoke token | — | — |
| GET | `/students/<id>/clearance` | Bearer (student: own; staff: any) | Full clearance with offices + outstanding | — | — |
| POST | `/students/<id>/holds` | Bearer (staff) | Add hold | — | `{office, reason}` |
| POST | `/holds/<id>/release` | Bearer (staff) | Release hold | — | — |
| GET | `/imports` | Bearer (staff) | List recent import runs | `limit` (1–100, default 20) | — |
| GET | `/exports/clearance` | Bearer (staff) | All students, masked IDs | `format` (json/csv), `overall`, `program` | — |
| GET | `/exports/rejects` | Bearer (staff) | Reject log | `format` (json/csv), `runs` (1–100, default 20) | — |
| GET | `/deadline` | Bearer (student, staff) | Working-day calculator | `start` (YYYY-MM-DD), `days` (0–366) | — |
| POST | `/sync/registrar` | Bearer (staff) | Fetch Registrar masterlist, upsert | — | — |

### Error Response Format

```json
{
  "error": {
    "code": "ERROR_CODE",
    "message": "Human-readable description"
  }
}
```

| HTTP Status | Error Code | Meaning |
|-------------|------------|---------|
| 400 | BAD_REQUEST | Invalid request body/params |
| 400 | BAD_JSON | Not valid JSON object |
| 400 | UNKNOWN_FIELD | Unexpected JSON field |
| 400 | MISSING_FIELD | Required field absent |
| 400 | UNKNOWN_PARAM | Unexpected query parameter |
| 400 | BAD_PARAM | Parameter failed validation |
| 400 | INVALID_STUDENT_ID | Student ID format invalid |
| 400 | INVALID_HOLD_ID | Hold ID not a whole number |
| 401 | UNAUTHORIZED | Missing/bad/expired token |
| 403 | FORBIDDEN | Role not permitted |
| 404 | NOT_FOUND | Endpoint or resource not found |
| 404 | STUDENT_NOT_FOUND | Student ID unknown |
| 404 | HOLD_NOT_FOUND | Hold ID unknown |
| 409 | DUPLICATE_HOLD | Same hold already active |
| 409 | ALREADY_RELEASED | Hold already released |
| 409 | SYNC_IN_PROGRESS | Another sync running |
| 413 | TOO_LARGE | Request body > 16 KB |
| 429 | TOO_MANY_ATTEMPTS | Login rate limit exceeded |
| 500 | INTERNAL | Unexpected server error |
| 500 | SYNC_NOT_CONFIGURED | Registrar not configured |
| 502 | UPSTREAM_ERROR | Registrar responded unexpectedly |
| 503 | DB_UNAVAILABLE | SQLite connection failed |
| 503 | UPSTREAM_UNAVAILABLE | Registrar or Holiday API down |

---

## Clearance Rules

### Per-Office Status

| Office | CLEARED When | HOLD When | PENDING When |
|--------|--------------|-----------|--------------|
| Registrar | Student record exists | — | — |
| Library | Imported row = CLEARED, or no row ("no library record") | Imported row = HOLD (books > 0 or fines > 0) | — |
| Accounting | Imported row = CLEARED (balance ≤ 0) | Imported row = HOLD (balance > 0) | No imported row ("no accounting record received") |

### Overall Status (Priority Order)

1. **Student status = LOA** → `NOT_APPLICABLE_LOA` (outstanding items still listed)
2. **Any office = HOLD** → `HOLD`
3. **Any office = PENDING** → `PENDING`
4. **Otherwise** → `CLEARED`

### Manual Holds

Active staff holds override imported status to `HOLD` for that office. Outstanding items include both imported and manual holds.

---

## Import Pipeline

### File Patterns

| Source | Pattern |
|--------|---------|
| Library | `library_export_YYYY-MM-DD.xml` |
| Accounting | `accounting_balances_YYYY-MM-DD.csv` |

Each data file **must** have a paired manifest: `<filename>.manifest.json`

### Manifest Structure

```json
{
  "file": "library_export_2026-11-20.xml",
  "source": "library",
  "sha256": "64-char-hex",
  "record_count": 150,
  "created_at": "2026-11-20T10:00:00+00:00",
  "nonce": "32-char-hex",
  "signature": "64-char-hex"
}
```

### Verification Steps (R14, R15)

1. **Structure**: Valid JSON, exactly 7 required keys, correct types
2. **Filename match**: `manifest.file` == actual filename
3. **HMAC-SHA256**: Signature valid using `HUB_HMAC_KEY`
4. **SHA-256**: Raw file bytes hash matches `manifest.sha256`
5. **Nonce replay**: `nonce` not in `used_nonces` table
6. **Record count**: Parsed records == `manifest.record_count`

### Disposition

| Result | Action |
|--------|--------|
| SUCCESS | Move file + manifest → `archive/<stamp>/` |
| REJECTED_FILE (except MANIFEST_MISSING) | Move → `archive/rejected/<stamp>/` |
| MANIFEST_MISSING | Leave in drop folder for retry |
| ERROR / CRASH | Leave in drop folder, log error |

### Logs

- `logs/import_<stamp>.log` — UTC timestamps, structured levels
- `logs/rejects_<stamp>.csv` — masked IDs, all reject reasons

---

## External Integrations

### Registrar API (R5)

| Aspect | Detail |
|--------|--------|
| Base URL | `REGISTRAR_BASE_URL` (default `http://127.0.0.1:8001/api/v1`) |
| Auth | `X-API-Key` header (`REGISTRAR_API_KEY`) |
| Pagination | `GET /students?page=N&size=20` (max 20/page, 100 pages) |
| Timeouts | Connect 3s, Read 10s |
| Retry | Only on HTTP 503, max 4 attempts, respects `Retry-After` (capped 30s) |
| Error mapping | 400→BAD_REQUEST, 401→AUTH_FAILED, 404→NOT_FOUND, 503→UNAVAILABLE, other→SERVER_ERROR |
| Bad JSON | Treated as error, not retried |

### Holiday API (R6)

| Aspect | Detail |
|--------|--------|
| Source | Nager.Date `https://date.nager.at/api/v3` (configurable `HOLIDAYS_BASE_URL`) |
| Country | PH (Philippines) |
| Cache | 24h memory (live), 5min memory (degraded), disk cache (`data/holidays_PH_YYYY.json`), built-in fixed-date fallback |
| Fallback | 11 fixed PH holidays + National Heroes Day (last Mon Aug) — **excludes Holy Week, Eid** |
| Warnings | Propagated to deadline response when fallback/cache used |

### Deadline Calculation

**Rule**: Start day not counted. Count forward skipping weekends (Sat/Sun) and PH holidays. `days=0` returns start date.

**Response**:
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

## CLI Client (R8)

**File**: `cli.py` — talks **only** to Hub REST API via HTTP.

| Feature | Implementation |
|---------|----------------|
| Token storage | `~/.dnsc_hub_token` (mode 0600, outside repo) |
| Password input | `getpass.getpass()` — hidden prompt, never CLI arg |
| Commands | `login`, `logout`, `clearance <id>`, `hold add/release`, `imports`, `deadline`, `sync`, `export clearance/rejects` |
| Global options | `--base-url` (default `http://127.0.0.1:8000/api/v1` or `HUB_BASE_URL`), `--timeout` (default 10s), `--format` (json/text) |
| Export options | `--format` (json/csv), `--out` (file), filters (`--overall`, `--program`, `--runs`) |
| Error output | Shows API `code` + `message` only — no stack traces |
| Dependencies | `requests` only — **no `hub.db` imports** |

---

## Testing (R17)

| Test File | Coverage |
|-----------|----------|
| `check_step32.py` | Holidays client: fake session (Part A) + live Nager.Date (Part B) — all assertions strict |
| `check_step61a.py` | CLI + API integration via Flask test client (9 test groups, no server needed) |
| `tests/test_clearance_hub.py` | 14 test classes, 40+ methods: mapping, APIs, SQL injection, tampered file/manifest, replay, wrong role/auth, LOA rule |

---

## Known Limitations (Documented)

| ID | Limitation | Rationale |
|----|------------|-----------|
| D72 | Older export imported after newer not blocked | Chronological import order assumed; file timestamps not compared |
| D115 | Holiday cache not thread-locked | Single-process Flask dev server; acceptable for scope |
| D116 | Sync doesn't record which staff user ran it | Audit via import_runs sufficient; staff ID not stored in sync summary |
| D125 | Log reject report vs API export CSV differ slightly | Both mask IDs; minor column differences due to different code paths |

---

## Configuration

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `HUB_SECRET_KEY` | Yes | — | Token HMAC key |
| `HUB_HMAC_KEY` | Yes | — | Manifest signing key |
| `REGISTRAR_API_KEY` | Yes | — | Registrar `X-API-Key` |
| `REGISTRAR_BASE_URL` | Yes | `http://127.0.0.1:8001/api/v1` | Registrar base URL |
| `HUB_DB_PATH` | No | `data/hub.db` | SQLite path |
| `HUB_PORT` | No | `8000` | Flask port |
| `HUB_TOKEN_TTL_MINUTES` | No | `60` | Token lifetime (1–1440) |
| `HOLIDAYS_BASE_URL` | No | `https://date.nager.at/api/v3` | Holiday API base |
| `HUB_DROP_DIR` | No | `drop_folder` | Import drop folder |
| `HUB_ARCHIVE_DIR` | No | `archive` | Import archive folder |
| `HUB_LOG_DIR` | No | `logs` | Import log folder |

---

## Folder Structure

```
IntegProgFinals/
├── cli.py                      # CLI client (R8)
├── check_step32.py             # Holidays verification
├── check_step61a.py            # CLI+API integration test
├── automate_imports.py         # Drop-folder automation (R1)
├── verify_manifest.py          # Standalone manifest checker
├── registrar_mock_api.py       # Registrar mock (R5)
├── requirements.txt
├── .env.example
├── .env                        # (not committed)
├── SOLUTION_DESIGN.md          # This file
├── EMERGING_TECH.md            # R4
├── RATER_CHECKLIST.md          # R18
├── design.md                   # UI implementation guide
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

## Do's and Don'ts

### Do

- Use `?` placeholders for **every** SQL value — never f-string SQL
- Validate all inputs against allow-lists (student ID regex, enum values, query params)
- Mask student IDs in **every** export, log, and error message
- Verify manifest **before** parsing file bytes
- Claim nonce **inside** the import transaction, after successful write
- Return standard error format: `{"error": {"code": "...", "message": "..."}}`
- Use UTC ISO-8601 timestamps everywhere (`datetime.now(timezone.utc).isoformat()`)
- Store money as integer centavos (4050 = 40.50) — never float
- Keep `HUB_SECRET_KEY` and `HUB_HMAC_KEY` out of Git (`.env` in `.gitignore`)

### Don't

- Don't import `hub.db` in `cli.py` — CLI talks HTTP only
- Don't log raw passwords, tokens, or HMAC keys
- Don't use pure black (`#000000`) — use `{colors.canvas}` (`#0d1117`)
- Don't add drop-shadow tiers — flat elevation with border/hairline only
- Don't use rounded buttons — `{rounded.none}` (0px) is the technical precision aesthetic
- Don't extract CTA colors from third-party widgets — brand primary is `{colors.primary}`
- Don't commit `.env` or any file containing secrets
- Don't hardcode ports, paths, or keys — use environment variables
- Don't use `localStorage` in any web artifact — session-only state

---

## Responsive Behavior (Technical)

| Context | Behavior |
|---------|----------|
| High load | Login rate limiting (5/user, 20/IP per 5min) protects PBKDF2 |
| Registrar down | Sync returns 503 `UPSTREAM_UNAVAILABLE` with `Retry-After: 10` |
| Holiday API down | Degrades to disk cache → built-in fallback; warnings propagated |
| Concurrent imports | File lock (`.automate_imports.lock`) prevents parallel runs |
| Large files | Manifest limited to 64 KB; data files to 10 MB |
| Replay attack | Nonce in `used_nonces` blocks re-import of same file |
| Tampered file | SHA-256 mismatch → `HASH_MISMATCH` reject |
| Tampered manifest | Bad HMAC → `BAD_SIGNATURE` reject |
| SQL injection | Parameterized queries + input validation → 400 `INVALID_STUDENT_ID` |

---

*End of Solution Design (R3)*