---
version: 1.0.0
name: DNSC-eClearance-Hub-emerging-tech
description: Emerging technology integration for the DNSC e-Clearance Hub — Verifiable Credentials (W3C VC) and Decentralized Identifiers (DIDs) for student clearance records. Provides tamper-evident, cryptographically verifiable claims that students can present to external employers or institutions without querying the Hub database. Architecture: Ed25519 digital signatures, JSON-LD context, W3C StatusList2021 revocation, REST API endpoint, CLI command.

# System tokens
vc-context-url: "https://www.w3.org/2018/credentials/v1"
vc-schema-url: "https://dnsc.edu.ph/credentials/clearance/v1"
did-method: "did:web"
did-domain: "hub.dnsc.edu.ph"
signature-algorithm: "Ed25519Signature2020"
revocation-mechanism: "StatusList2021"
estimated-implementation-hours: 18

# Colors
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

# Typography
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

# Spacing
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

# Rounded
rounded:
  none: 0px
  sm: 4px
  md: 6px
  lg: 8px
  full: 9999px
---

## Overview

As an emerging technology component (R4) for the DNSC e-Clearance Hub, we propose integrating **Verifiable Credentials (W3C VC)** and **Decentralized Identifiers (DID)** for student clearance records. 

### What It Is

Verifiable Credentials are tamper-evident, cryptographically signed digital documents that prove claims about a subject. In our context, the Hub acts as the **Issuer**, the student is the **Holder**, and third parties (employers, transfer universities, government agencies) act as **Verifiers**.

### Why It Fits

Currently, clearance status lives exclusively inside the Hub database. External verifiers must either query the Hub REST API (requires credentials/integration) or trust a static PDF/CSV export (forgeable, unverifiable). VCs allow a student to carry a **self-contained, cryptographically signed proof** of their clearance status that any verifier can check offline against the Hub's public DID document and revocation list.

---

## Architecture & Data Flow

```
┌──────────────┐     1. Request VC      ┌──────────────┐
│   Student    │───────────────────────►│  Hub REST    │
│  (CLI / UI)  │                        │  API         │
└──────────────┘                        └──────┬───────┘
       ▲                                       │
       │ 2. Returns signed VC                  │ 3. Query DB
       │    (JSON-LD + Ed25519 proof)          ▼
       │                               ┌──────────────┐
       └───────────────────────────────│    SQLite    │
                                       │   (hub.db)   │
                                       └──────────────┘
                                               │
                                               │ 4. Publish revocation bit
                                               ▼
       ┌──────────────┐     5. Present VC      ┌──────────────┐
       │   External   │───────────────────────►│  Verifier    │
       │   Employer   │   (Offline check)      │  (App / Lib) │
       └──────────────┘                        └──────────────┘
```

---

## Credential Schema (JSON-LD)

```json
{
  "@context": [
    "https://www.w3.org/2018/credentials/v1",
    "https://dnsc.edu.ph/credentials/clearance/v1"
  ],
  "id": "urn:uuid:f81d4fae-7dec-11d0-a765-00a0c91e6bf6",
  "type": ["VerifiableCredential", "ClearanceCredential"],
  "issuer": "did:web:hub.dnsc.edu.ph",
  "issuanceDate": "2026-11-30T10:00:00Z",
  "expirationDate": "2027-03-30T23:59:59Z",
  "credentialSubject": {
    "id": "did:dnsc:student:2025-12345",
    "studentId": "2025-12345",
    "programCode": "IT",
    "yearLevel": 3,
    "status": "ENROLLED",
    "clearance": {
      "overall": "CLEARED",
      "registrar": "CLEARED",
      "library": "CLEARED",
      "accounting": "CLEARED",
      "outstanding": []
    },
    "term": "1S 2026-2027"
  },
  "evidence": [{
    "id": "urn:dnsc:import:run:42",
    "type": ["DocumentVerification"],
    "verifier": "did:web:hub.dnsc.edu.ph"
  }],
  "proof": {
    "type": "Ed25519Signature2020",
    "created": "2026-11-30T10:00:00Z",
    "verificationMethod": "did:web:hub.dnsc.edu.ph#key-1",
    "proofPurpose": "assertionMethod",
    "proofValue": "z3y9aB7c... (Base58Ed25519 signature)"
  }
}
```

---

## Implementation Plan

### 1. New Module (`hub/credentials.py`)
- Key management: Load Ed25519 private key from `HUB_VC_PRIVATE_KEY` environment variable.
- VC builder: Construct JSON-LD payload from `clearance.compute_overall()`.
- Signing: Compute signature over canonicalized document using `ed25519` library.

### 2. New API Endpoint (`hub/app.py`)
- `GET /api/v1/students/<id>/credential`
- **Auth**: Bearer token (student for own, staff for any).
- **Response**: Signed JSON-LD Verifiable Credential.

### 3. CLI Integration (`cli.py`)
- New command: `cli.py credential <student_id> --out clearance.vc.json`
- Fetches credential over HTTP, saves to file.

### 4. Revocation (`StatusList2021`)
- Maintain a bitstring in SQLite (`credential_status` table).
- When a hold is added or status changes, flip bit to `1` (revoked).
- Verifiers fetch `https://hub.dnsc.edu.ph/credentials/status/list.json` to check validity.

---

## Justification & Industry Alignment

| Criterion | Assessment |
|-----------|------------|
| **Standardization** | W3C Recommendation (VC Data Model 1.1, DID Core 1.0, StatusList2021) |
| **Global Adoption** | EU eIDAS 2.0 (European Digital Identity Wallet), W3C Verifiable Credentials ecosystem, CHED digital diploma initiatives |
| **Privacy** | Zero-knowledge proof (ZKP) capability — student can prove "I am cleared" without revealing GPA, fines, or other office details |
| **Portability** | Students store credentials in digital wallet apps; share instantly with employers |
| **Security** | Cryptographically unforgeable; revocation list prevents use of outdated clearances |

---

## Alternative Technologies Considered

| Technology | Why Rejected |
|------------|--------------|
| **Blockchain anchoring** (Ethereum / Polygon) | Unnecessary complexity, transaction latency, gas fees; W3C VC + StatusList2021 achieves trust without chain overhead |
| **JWT Bearer tokens** | Tied directly to Hub auth lifecycle; not designed for long-term credential presentation to external verifiers |
| **Digitally signed PDF (PAdES)** | Not machine-readable, hard to parse programmatically, complex revocation management |

---

## Demo Script (R4)

1. Request VC via CLI: `python cli.py credential 2025-12345 --out my_clearance.vc.json`
2. Inspect JSON-LD output showing credential subject and `proof` block.
3. Run verification tool: `python -m hub.verify_vc my_clearance.vc.json` → Output: `VALID (Signed by did:web:hub.dnsc.edu.ph)`
4. Add a hold via staff CLI: `python cli.py hold add --student-id 2025-12345 --office library --reason "book"`
5. Re-verify credential → Output: `REVOKED (StatusList2021 bit set)`

---

*End of Emerging Technology Component (R4)*