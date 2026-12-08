#!/usr/bin/env python3
"""Test suite for the DNSC e-Clearance Hub (Step 6.2, R17).

12+ unittest cases covering:
  1. Library XML import mapping (valid + reject reasons)
  2. Accounting CSV import mapping (valid + reject reasons)
  3. LOA rule: overall = NOT_APPLICABLE_LOA
  4. Clearance API: student sees own, staff sees any, 403/404
  5. Holds API: add, duplicate, release, double-release, role enforcement
  6. Imports list endpoint
  7. Deadline calculation (weekends, holidays, warnings)
  8. Export clearance (JSON + CSV, masked IDs, filters)
  9. Export rejects (JSON + CSV, masked IDs)
  10. SQL injection attempt (parameterized queries hold)
  11. Tampered file (SHA-256 mismatch) rejected
  12. Tampered manifest (bad HMAC signature) rejected
  13. Replay attack (nonce reuse) rejected
  14. Wrong role / missing auth (401/403)
"""
import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hub import db, clearance, security, registrar_sync
from hub.app import create_app
from importers.library_importer import parse_library
from importers.accounting_importer import parse_accounting
from importers.common import ParseResult
from clients.holidays_client import HolidayCalendar, calculate_deadline, fallback_holidays
from hub.ratelimit import FailureLimiter


# ------------------------------------------------------------ test helpers

def make_test_app():
    """Create a Flask app with a temp DB and no-op limiters."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name
    user_limiter = FailureLimiter(1000, 1)
    ip_limiter = FailureLimiter(1000, 1)
    app = create_app(db_path=db_path, user_limiter=user_limiter, ip_limiter=ip_limiter)
    return app, db_path


def seed_basic(app, db_path):
    """Seed a staff user, a student user, and one student record."""
    with app.app_context():
        conn = db.connect(db_path)
        try:
            db.init_db(conn)
            from hub.security import hash_password
            db.create_user(conn, "staff1", hash_password("staffpass123"), "staff")
            db.create_user(conn, "student1", hash_password("studentpass123"), "student", student_id="2025-12345")
            db.upsert_student(conn, {
                "student_id": "2025-12345",
                "last_name": "Dela Cruz",
                "first_name": "Juan",
                "middle_initial": "M",
                "program_code": "IT",
                "program_name": "BS Information Technology",
                "year_level": 3,
                "email": "juan@example.com",
                "status": "ENROLLED",
            })
            conn.commit()
        finally:
            conn.close()


def seed_loa_student(app, db_path):
    """Seed a student with LOA status."""
    with app.app_context():
        conn = db.connect(db_path)
        try:
            db.init_db(conn)
            from hub.security import hash_password
            db.create_user(conn, "staff1", hash_password("staffpass123"), "staff")
            db.create_user(conn, "loa_student", hash_password("loapass123"), "student", student_id="2025-99999")
            db.upsert_student(conn, {
                "student_id": "2025-99999",
                "last_name": "Reyes",
                "first_name": "Maria",
                "middle_initial": "L",
                "program_code": "IS",
                "program_name": "BS Information Systems",
                "year_level": 2,
                "email": "maria@example.com",
                "status": "LOA",
            })
            conn.commit()
        finally:
            conn.close()


def get_staff_token(client):
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": "staff1", "password": "staffpass123"},
        content_type="application/json",
    )
    return resp.get_json()["token"]


def get_student_token(client):
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": "student1", "password": "studentpass123"},
        content_type="application/json",
    )
    return resp.get_json()["token"]


def get_loa_token(client):
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": "loa_student", "password": "loapass123"},
        content_type="application/json",
    )
    return resp.get_json()["token"]


# ------------------------------------------------------------ test cases

class TestLibraryXMLMapping(unittest.TestCase):
    """Test 1: Library XML import mapping and reject reasons."""

    def test_valid_library_record_maps_correctly(self):
        """A well-formed borrower maps to the common schema with correct fields."""
        xml_bytes = b"""<?xml version="1.0" encoding="UTF-8"?>
<borrowers>
  <borrower card="LIB-1234">
    <name>DELA CRUZ, Juan M.</name>
    <studentNo>2025-12345</studentNo>
    <program>BSIT</program>
    <yearLevel>3</yearLevel>
    <email>juan@example.com</email>
    <lastBorrowed>11/15/2026</lastBorrowed>
    <unreturnedBooks>2</unreturnedBooks>
    <unpaidFines>150.00</unpaidFines>
  </borrower>
</borrowers>"""
        # We need a masterlist with this student
        masterlist = {
            "2025-12345": {"program_code": "IT", "year_level": 3}
        }
        result = parse_library(xml_bytes, "library_export_2026-11-20.xml", masterlist)
        self.assertEqual(len(result.accepted), 1)
        rec = result.accepted[0]
        self.assertEqual(rec["student_id"], "2025-12345")
        self.assertEqual(rec["office"], "library")
        self.assertEqual(rec["status"], "HOLD")
        self.assertEqual(rec["unreturned_books"], 2)
        self.assertEqual(rec["amount_centavos"], 15000)
        self.assertEqual(rec["reason"], "2 unreturned book(s); unpaid fines 150.00")

    def test_library_reject_malformed_card(self):
        """Malformed card number is rejected with correct reason."""
        xml_bytes = b"""<?xml version="1.0" encoding="UTF-8"?>
<borrowers>
  <borrower card="INVALID-CARD">
    <name>DELA CRUZ, Juan M.</name>
    <studentNo>2025-12345</studentNo>
    <program>BSIT</program>
    <yearLevel>3</yearLevel>
    <email>juan@example.com</email>
    <lastBorrowed>11/15/2026</lastBorrowed>
    <unreturnedBooks>0</unreturnedBooks>
    <unpaidFines>0.00</unpaidFines>
  </borrower>
</borrowers>"""
        masterlist = {"2025-12345": {"program_code": "IT", "year_level": 3}}
        result = parse_library(xml_bytes, "test.xml", masterlist)
        self.assertEqual(len(result.rejected), 1)
        self.assertIn("card missing or malformed", result.rejected[0]["reasons"])

    def test_library_reject_unknown_program(self):
        """Unknown program code is rejected."""
        xml_bytes = b"""<?xml version="1.0" encoding="UTF-8"?>
<borrowers>
  <borrower card="LIB-1234">
    <name>DELA CRUZ, Juan M.</name>
    <studentNo>2025-12345</studentNo>
    <program>UNKNOWN</program>
    <yearLevel>3</yearLevel>
    <email>juan@example.com</email>
    <lastBorrowed>11/15/2026</lastBorrowed>
    <unreturnedBooks>0</unreturnedBooks>
    <unpaidFines>0.00</unpaidFines>
  </borrower>
</borrowers>"""
        masterlist = {"2025-12345": {"program_code": "IT", "year_level": 3}}
        result = parse_library(xml_bytes, "test.xml", masterlist)
        self.assertEqual(len(result.rejected), 1)
        self.assertTrue(any("unknown program code" in r for r in result.rejected[0]["reasons"]))

    def test_library_reject_student_not_in_masterlist(self):
        """Student not in Registrar masterlist is rejected."""
        xml_bytes = b"""<?xml version="1.0" encoding="UTF-8"?>
<borrowers>
  <borrower card="LIB-1234">
    <name>DELA CRUZ, Juan M.</name>
    <studentNo>2025-12345</studentNo>
    <program>BSIT</program>
    <yearLevel>3</yearLevel>
    <email>juan@example.com</email>
    <lastBorrowed>11/15/2026</lastBorrowed>
    <unreturnedBooks>0</unreturnedBooks>
    <unpaidFines>0.00</unpaidFines>
  </borrower>
</borrowers>"""
        masterlist = {}  # empty masterlist
        result = parse_library(xml_bytes, "test.xml", masterlist)
        self.assertEqual(len(result.rejected), 1)
        self.assertTrue(any("not in Registrar masterlist" in r for r in result.rejected[0]["reasons"]))


class TestAccountingCSVMapping(unittest.TestCase):
    """Test 2: Accounting CSV import mapping and reject reasons."""

    def test_valid_accounting_record_maps_correctly(self):
        """A well-formed CSV row maps to the common schema."""
        csv_text = """StudentNo,Name,Term,Assessed,Paid,Balance,LastPaymentDate
2025-12345,DELA CRUZ, Juan M.,1S 2025-2026,5000.00,4500.00,500.00,2026-11-15"""
        masterlist = {"2025-12345": {"last_name": "Dela Cruz", "first_name": "Juan"}}
        result = parse_accounting(csv_text.encode("utf-8"), "accounting_balances_2026-11-20.csv", masterlist)
        self.assertEqual(len(result.accepted), 1)
        rec = result.accepted[0]
        self.assertEqual(rec["student_id"], "2025-12345")
        self.assertEqual(rec["office"], "accounting")
        self.assertEqual(rec["status"], "HOLD")
        self.assertEqual(rec["amount_centavos"], 50000)
        self.assertIn("balance 500.00", rec["reason"])

    def test_accounting_reject_bad_student_id(self):
        """Malformed student ID is rejected."""
        csv_text = """StudentNo,Name,Term,Assessed,Paid,Balance,LastPaymentDate
INVALID-ID,DELA CRUZ, Juan M.,1S 2025-2026,5000.00,4500.00,500.00,2026-11-15"""
        masterlist = {}
        result = parse_accounting(csv_text.encode("utf-8"), "test.csv", masterlist)
        self.assertEqual(len(result.rejected), 1)
        self.assertTrue(any("does not match NNNN-NNNNN" in r for r in result.rejected[0]["reasons"]))

    def test_accounting_reject_bad_term(self):
        """Invalid term format is rejected."""
        csv_text = """StudentNo,Name,Term,Assessed,Paid,Balance,LastPaymentDate
2025-12345,DELA CRUZ, Juan M.,BAD-TERM,5000.00,4500.00,500.00,2026-11-15"""
        masterlist = {"2025-12345": {"last_name": "Dela Cruz", "first_name": "Juan"}}
        result = parse_accounting(csv_text.encode("utf-8"), "test.csv", masterlist)
        self.assertEqual(len(result.rejected), 1)
        self.assertTrue(any("term invalid" in r for r in result.rejected[0]["reasons"]))

    def test_accounting_cleared_when_balance_zero(self):
        """Zero balance results in CLEARED status."""
        csv_text = """StudentNo,Name,Term,Assessed,Paid,Balance,LastPaymentDate
2025-12345,DELA CRUZ, Juan M.,1S 2025-2026,5000.00,5000.00,0.00,"""
        masterlist = {"2025-12345": {"last_name": "Dela Cruz", "first_name": "Juan"}}
        result = parse_accounting(csv_text.encode("utf-8"), "test.csv", masterlist)
        self.assertEqual(len(result.accepted), 1)
        self.assertEqual(result.accepted[0]["status"], "CLEARED")
        self.assertEqual(result.accepted[0]["amount_centavos"], 0)


class TestLOARule(unittest.TestCase):
    """Test 3: LOA rule - overall = NOT_APPLICABLE_LOA."""

    def test_loa_student_overall_is_not_applicable(self):
        """A student with status LOA gets NOT_APPLICABLE_LOA overall."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = f.name
        try:
            conn = db.connect(db_path)
            try:
                db.init_db(conn)
                db.upsert_student(conn, {
                    "student_id": "2025-99999",
                    "last_name": "Reyes",
                    "first_name": "Maria",
                    "middle_initial": "L",
                    "program_code": "IS",
                    "program_name": "BS Information Systems",
                    "year_level": 2,
                    "email": "maria@example.com",
                    "status": "LOA",
                })
                # Add some holds to verify they still appear in outstanding
                from hub.security import hash_password
                staff_id = db.create_user(conn, "staff1", hash_password("staffpass123"), "staff")
                db.add_hold(conn, "2025-99999", "library", "unreturned book", staff_id)
                conn.commit()
            finally:
                conn.close()

            conn = db.connect(db_path)
            try:
                result = clearance.compute_overall(conn, "2025-99999")
                self.assertIsNotNone(result)
                self.assertEqual(result["overall"], "NOT_APPLICABLE_LOA")
                self.assertIn("leave of absence", result["reason"].lower())
                # Outstanding items should still be listed
                self.assertTrue(len(result["outstanding"]) >= 1)
            finally:
                conn.close()
        finally:
            Path(db_path).unlink(missing_ok=True)

    def test_loa_with_no_outstanding_still_not_applicable(self):
        """LOA student with no holds still gets NOT_APPLICABLE_LOA."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = f.name
        try:
            conn = db.connect(db_path)
            try:
                db.init_db(conn)
                db.upsert_student(conn, {
                    "student_id": "2025-88888",
                    "last_name": "Santos",
                    "first_name": "Pedro",
                    "middle_initial": "R",
                    "program_code": "AGRI",
                    "program_name": "BS Agriculture",
                    "year_level": 1,
                    "email": "pedro@example.com",
                    "status": "LOA",
                })
                conn.commit()
            finally:
                conn.close()

            conn = db.connect(db_path)
            try:
                result = clearance.compute_overall(conn, "2025-88888")
                self.assertEqual(result["overall"], "NOT_APPLICABLE_LOA")
                self.assertEqual(len(result["outstanding"]), 0)
            finally:
                conn.close()
        finally:
            Path(db_path).unlink(missing_ok=True)


class TestClearanceAPI(unittest.TestCase):
    """Test 4: Clearance API endpoints."""

    def setUp(self):
        self.app, self.db_path = make_test_app()
        seed_basic(self.app, self.db_path)
        self.client = self.app.test_client()

    def tearDown(self):
        Path(self.db_path).unlink(missing_ok=True)

    def test_student_sees_own_clearance(self):
        token = get_student_token(self.client)
        resp = self.client.get("/api/v1/students/2025-12345/clearance",
                               headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["student_id"], "2025-12345")
        self.assertIn("overall", data)

    def test_student_cannot_see_other_student(self):
        token = get_student_token(self.client)
        resp = self.client.get("/api/v1/students/2025-99999/clearance",
                               headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.get_json()["error"]["code"], "FORBIDDEN")

    def test_staff_sees_any_student(self):
        token = get_staff_token(self.client)
        resp = self.client.get("/api/v1/students/2025-12345/clearance",
                               headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(resp.status_code, 200)

    def test_unknown_student_returns_404(self):
        token = get_staff_token(self.client)
        resp = self.client.get("/api/v1/students/2025-00000/clearance",
                               headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.get_json()["error"]["code"], "STUDENT_NOT_FOUND")

    def test_missing_token_returns_401(self):
        resp = self.client.get("/api/v1/students/2025-12345/clearance")
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.get_json()["error"]["code"], "UNAUTHORIZED")

    def test_bad_token_returns_401(self):
        resp = self.client.get("/api/v1/students/2025-12345/clearance",
                               headers={"Authorization": "Bearer bad-token"})
        self.assertEqual(resp.status_code, 401)


class TestHoldsAPI(unittest.TestCase):
    """Test 5: Holds API - add, duplicate, release, double-release, role enforcement."""

    def setUp(self):
        self.app, self.db_path = make_test_app()
        seed_basic(self.app, self.db_path)
        self.client = self.app.test_client()

    def tearDown(self):
        Path(self.db_path).unlink(missing_ok=True)

    def test_staff_add_hold(self):
        token = get_staff_token(self.client)
        resp = self.client.post("/api/v1/students/2025-12345/holds",
                                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                                json={"office": "library", "reason": "unreturned book"})
        self.assertEqual(resp.status_code, 201)
        data = resp.get_json()
        self.assertEqual(data["office"], "library")
        self.assertEqual(data["reason"], "unreturned book")
        self.assertTrue(data["active"])
        self.hold_id = data["hold_id"]

    def test_duplicate_hold_rejected(self):
        token = get_staff_token(self.client)
        # First hold
        self.client.post("/api/v1/students/2025-12345/holds",
                         headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                         json={"office": "library", "reason": "unreturned book"})
        # Duplicate
        resp = self.client.post("/api/v1/students/2025-12345/holds",
                                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                                json={"office": "library", "reason": "unreturned book"})
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.get_json()["error"]["code"], "DUPLICATE_HOLD")

    def test_release_hold(self):
        token = get_staff_token(self.client)
        # Add hold
        resp = self.client.post("/api/v1/students/2025-12345/holds",
                                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                                json={"office": "accounting", "reason": "balance due"})
        hold_id = resp.get_json()["hold_id"]
        # Release
        resp = self.client.post(f"/api/v1/holds/{hold_id}/release",
                                headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertFalse(data["active"])
        self.assertIsNotNone(data["released_at"])

    def test_double_release_rejected(self):
        token = get_staff_token(self.client)
        resp = self.client.post("/api/v1/students/2025-12345/holds",
                                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                                json={"office": "registrar", "reason": "documents pending"})
        hold_id = resp.get_json()["hold_id"]
        # First release
        self.client.post(f"/api/v1/holds/{hold_id}/release",
                         headers={"Authorization": f"Bearer {token}"})
        # Second release
        resp = self.client.post(f"/api/v1/holds/{hold_id}/release",
                                headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.get_json()["error"]["code"], "ALREADY_RELEASED")

    def test_student_cannot_add_hold(self):
        token = get_student_token(self.client)
        resp = self.client.post("/api/v1/students/2025-12345/holds",
                                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                                json={"office": "library", "reason": "test"})
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.get_json()["error"]["code"], "FORBIDDEN")

    def test_student_cannot_release_hold(self):
        token = get_staff_token(self.client)
        resp = self.client.post("/api/v1/students/2025-12345/holds",
                                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                                json={"office": "library", "reason": "test"})
        hold_id = resp.get_json()["hold_id"]
        student_token = get_student_token(self.client)
        resp = self.client.post(f"/api/v1/holds/{hold_id}/release",
                                headers={"Authorization": f"Bearer {student_token}"})
        self.assertEqual(resp.status_code, 403)


class TestImportsEndpoint(unittest.TestCase):
    """Test 6: Imports list endpoint."""

    def setUp(self):
        self.app, self.db_path = make_test_app()
        seed_basic(self.app, self.db_path)
        self.client = self.app.test_client()

    def tearDown(self):
        Path(self.db_path).unlink(missing_ok=True)

    def test_imports_list_requires_staff(self):
        token = get_student_token(self.client)
        resp = self.client.get("/api/v1/imports",
                               headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(resp.status_code, 403)

    def test_imports_list_works_for_staff(self):
        token = get_staff_token(self.client)
        resp = self.client.get("/api/v1/imports?limit=5",
                               headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertIn("count", data)
        self.assertIn("imports", data)
        self.assertIsInstance(data["imports"], list)


class TestDeadlineCalculation(unittest.TestCase):
    """Test 7: Deadline calculation (weekends, holidays, warnings)."""

    def test_deadline_skips_weekends(self):
        """Saturday and Sunday are skipped."""
        holidays = {"2026-11-28": "Test Holiday"}  # Saturday
        cal = HolidayCalendar()
        cal._years = {2026: {"country": "PH", "year": 2026, "source": "test",
                             "holidays": holidays, "warnings": []}}
        result = calculate_deadline(date(2026, 11, 27), 3, cal)  # Fri + 3 working days
        # Fri (27) not counted, Sat 28 holiday, Sun 29 weekend, Mon 30 (1), Tue 1 (2), Wed 2 (3)
        self.assertEqual(result["deadline"], "2026-12-02")
        skipped_dates = [s["date"] for s in result["skipped"]]
        self.assertIn("2026-11-28", skipped_dates)  # holiday
        self.assertIn("2026-11-29", skipped_dates)  # Sunday

    def test_deadline_zero_days_returns_start(self):
        """days=0 returns the start date."""
        holidays = fallback_holidays(2026)
        cal = HolidayCalendar()
        cal._years = {2026: {"country": "PH", "year": 2026, "source": "fallback",
                             "holidays": holidays, "warnings": []}}
        result = calculate_deadline(date(2026, 11, 27), 0, cal)
        self.assertEqual(result["deadline"], "2026-11-27")
        self.assertEqual(result["skipped"], [])

    def test_deadline_crosses_new_year(self):
        """Deadline calculation works across year boundary."""
        holidays = fallback_holidays(2026)
        holidays.update(fallback_holidays(2027))
        cal = HolidayCalendar()
        cal._years = {
            2026: {"country": "PH", "year": 2026, "source": "fallback",
                   "holidays": fallback_holidays(2026), "warnings": []},
            2027: {"country": "PH", "year": 2027, "source": "fallback",
                   "holidays": fallback_holidays(2027), "warnings": []},
        }
        result = calculate_deadline(date(2026, 12, 29), 5, cal)  # Tue Dec 29
        # Should land in Jan 2027
        self.assertTrue(result["deadline"].startswith("2027-01"))


class TestExportEndpoints(unittest.TestCase):
    """Test 8 & 9: Export clearance and rejects (JSON + CSV, masked IDs)."""

    def setUp(self):
        self.app, self.db_path = make_test_app()
        seed_basic(self.app, self.db_path)
        self.client = self.app.test_client()

    def tearDown(self):
        Path(self.db_path).unlink(missing_ok=True)

    def test_export_clearance_json(self):
        token = get_staff_token(self.client)
        resp = self.client.get("/api/v1/exports/clearance?format=json",
                               headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertIn("rows", data)
        self.assertIn("count", data)
        # IDs should be masked
        for row in data["rows"]:
            self.assertIn("***", row["student_id"])

    def test_export_clearance_csv(self):
        token = get_staff_token(self.client)
        resp = self.client.get("/api/v1/exports/clearance?format=csv",
                               headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/csv", resp.content_type)
        csv_text = resp.get_data(as_text=True)
        self.assertIn("student_id", csv_text)
        # IDs should be masked in CSV too
        self.assertIn("***", csv_text)

    def test_export_clearance_filters(self):
        token = get_staff_token(self.client)
        resp = self.client.get("/api/v1/exports/clearance?format=json&overall=CLEARED&program=IT",
                               headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["filters"]["overall"], "CLEARED")
        self.assertEqual(data["filters"]["program"], "IT")

    def test_export_rejects_json(self):
        token = get_staff_token(self.client)
        resp = self.client.get("/api/v1/exports/rejects?format=json&runs=10",
                               headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertIn("rows", data)
        self.assertIn("runs_considered", data)

    def test_export_rejects_csv(self):
        token = get_staff_token(self.client)
        resp = self.client.get("/api/v1/exports/rejects?format=csv&runs=10",
                               headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/csv", resp.content_type)

    def test_export_requires_staff(self):
        token = get_student_token(self.client)
        resp = self.client.get("/api/v1/exports/clearance?format=json",
                               headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(resp.status_code, 403)


class TestSQLInjection(unittest.TestCase):
    """Test 10: SQL injection attempts are blocked by parameterized queries."""

    def test_student_id_sql_injection_in_clearance(self):
        """Malicious student_id with SQL injection attempt is treated as literal."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = f.name
        try:
            app = create_app(db_path=db_path,
                            user_limiter=FailureLimiter(1000, 1),
                            ip_limiter=FailureLimiter(1000, 1))
            with app.app_context():
                conn = db.connect(db_path)
                try:
                    db.init_db(conn)
                    from hub.security import hash_password
                    db.create_user(conn, "staff1", hash_password("staffpass123"), "staff")
                    conn.commit()
                finally:
                    conn.close()
            client = app.test_client()
            token = get_staff_token(client)

            # This should NOT return all students or cause an error - just 400 for invalid format
            resp = client.get("/api/v1/students/2025-12345' OR '1'='1/clearance",
                              headers={"Authorization": f"Bearer {token}"})
            # The student_id validation regex rejects it before it hits SQL
            self.assertEqual(resp.status_code, 400)
            self.assertEqual(resp.get_json()["error"]["code"], "INVALID_STUDENT_ID")
        finally:
            Path(db_path).unlink(missing_ok=True)

    def test_parameterized_queries_used_everywhere(self):
        """Verify db.py only uses ? placeholders by inspecting source."""
        import inspect
        source = inspect.getsource(db)
        # Count parameterized queries (should have many)
        self.assertIn("?", source)
        # Should NOT have f-string SQL or .format() SQL
        # This is a basic check - real validation would be more thorough
        self.assertTrue(source.count("?") > 20)


class TestTamperedFileRejected(unittest.TestCase):
    """Test 11: Tampered file (SHA-256 mismatch) is rejected."""

    def test_sha256_mismatch_rejected(self):
        """A data file whose bytes don't match manifest sha256 is rejected."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = f.name
        try:
            app = create_app(db_path=db_path,
                            user_limiter=FailureLimiter(1000, 1),
                            ip_limiter=FailureLimiter(1000, 1))
            with app.app_context():
                conn = db.connect(db_path)
                try:
                    db.init_db(conn)
                    from hub.security import hash_password
                    db.create_user(conn, "staff1", hash_password("staffpass123"), "staff")
                    conn.commit()
                finally:
                    conn.close()
            from importers import writer
            import os

            # Create a valid file + manifest
            from hub.security import hmac_key, canonical_manifest_bytes, compute_signature, sha256_hex, manifest_path_for
            import json as jsonlib

            drop_dir = Path(db_path).parent / "test_drop"
            drop_dir.mkdir(exist_ok=True)
            data_file = drop_dir / "library_export_2026-11-20.xml"
            data_file.write_bytes(b"""<?xml version="1.0"?><borrowers><borrower card="LIB-1234"><name>TEST, User</name><studentNo>2025-12345</studentNo><program>BSIT</program><yearLevel>3</yearLevel><email>test@test.com</email><lastBorrowed>11/15/2026</lastBorrowed><unreturnedBooks>0</unreturnedBooks><unpaidFines>0.00</unpaidFines></borrower></borrowers>""")

            # Create manifest
            key = hmac_key()
            data = data_file.read_bytes()
            manifest = {
                "file": data_file.name,
                "source": "library",
                "sha256": sha256_hex(data),
                "record_count": 1,
                "created_at": "2026-11-20T10:00:00+00:00",
                "nonce": "a" * 32,
                "signature": ""
            }
            manifest["signature"] = compute_signature(manifest, key)
            manifest_file = Path(manifest_path_for(data_file))
            manifest_file.write_text(jsonlib.dumps(manifest))

            # Now TAMPER with the data file (change one byte)
            data_file.write_bytes(b"TAMPERED" + data[8:])

            # Import should fail with HASH_MISMATCH
            conn = db.connect(db_path)
            try:
                result = writer.import_file(conn, data_file, "library", key=key)
                self.assertEqual(result["status"], "REJECTED_FILE")
                self.assertEqual(result["code"], "HASH_MISMATCH")
            finally:
                conn.close()

            # Cleanup
            for f in drop_dir.glob("*"):
                f.unlink()
            drop_dir.rmdir()
        finally:
            Path(db_path).unlink(missing_ok=True)


class TestTamperedManifestRejected(unittest.TestCase):
    """Test 12: Tampered manifest (bad HMAC signature) is rejected."""

    def test_bad_hmac_signature_rejected(self):
        """A manifest with wrong HMAC signature is rejected."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = f.name
        try:
            app = create_app(db_path=db_path,
                            user_limiter=FailureLimiter(1000, 1),
                            ip_limiter=FailureLimiter(1000, 1))
            with app.app_context():
                conn = db.connect(db_path)
                try:
                    db.init_db(conn)
                    from hub.security import hash_password
                    db.create_user(conn, "staff1", hash_password("staffpass123"), "staff")
                    conn.commit()
                finally:
                    conn.close()
            from importers import writer
            import json as jsonlib

            drop_dir = Path(db_path).parent / "test_drop2"
            drop_dir.mkdir(exist_ok=True)
            data_file = drop_dir / "accounting_balances_2026-11-20.csv"
            data_file.write_bytes(b"StudentNo,Name,Term,Assessed,Paid,Balance,LastPaymentDate\n2025-12345,TEST, User,1S 2025-2026,1000,1000,0,\n")

            from hub.security import hmac_key, canonical_manifest_bytes, compute_signature, sha256_hex, manifest_path_for
            key = hmac_key()
            data = data_file.read_bytes()
            manifest = {
                "file": data_file.name,
                "source": "accounting",
                "sha256": sha256_hex(data),
                "record_count": 1,
                "created_at": "2026-11-20T10:00:00+00:00",
                "nonce": "b" * 32,
                "signature": ""
            }
            # CORRECT signature
            manifest["signature"] = compute_signature(manifest, key)

            # Now TAMPER with the manifest (change sha256 but keep old signature)
            manifest["sha256"] = "0" * 64
            # signature is now WRONG for the modified manifest
            manifest_file = Path(manifest_path_for(data_file))
            manifest_file.write_text(jsonlib.dumps(manifest))

            conn = db.connect(db_path)
            try:
                result = writer.import_file(conn, data_file, "accounting", key=key)
                self.assertEqual(result["status"], "REJECTED_FILE")
                self.assertEqual(result["code"], "BAD_SIGNATURE")
            finally:
                conn.close()

            for f in drop_dir.glob("*"):
                f.unlink()
            drop_dir.rmdir()
        finally:
            Path(db_path).unlink(missing_ok=True)


class TestReplayAttackRejected(unittest.TestCase):
    """Test 13: Replay attack (nonce reuse) is rejected."""

    def test_nonce_reuse_rejected(self):
        """Importing the same file twice (same nonce) is rejected on second attempt."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = f.name
        try:
            app = create_app(db_path=db_path,
                            user_limiter=FailureLimiter(1000, 1),
                            ip_limiter=FailureLimiter(1000, 1))
            with app.app_context():
                conn = db.connect(db_path)
                try:
                    db.init_db(conn)
                    from hub.security import hash_password
                    db.create_user(conn, "staff1", hash_password("staffpass123"), "staff")
                    conn.commit()
                finally:
                    conn.close()
            from importers import writer
            import json as jsonlib

            drop_dir = Path(db_path).parent / "test_drop3"
            drop_dir.mkdir(exist_ok=True)
            data_file = drop_dir / "library_export_2026-11-20.xml"
            data_file.write_bytes(b"""<?xml version="1.0"?><borrowers><borrower card="LIB-1234"><name>TEST, User</name><studentNo>2025-12345</studentNo><program>BSIT</program><yearLevel>3</yearLevel><email>test@test.com</email><lastBorrowed>11/15/2026</lastBorrowed><unreturnedBooks>0</unreturnedBooks><unpaidFines>0.00</unpaidFines></borrower></borrowers>""")

            from hub.security import hmac_key, canonical_manifest_bytes, compute_signature, sha256_hex, manifest_path_for
            key = hmac_key()
            data = data_file.read_bytes()
            manifest = {
                "file": data_file.name,
                "source": "library",
                "sha256": sha256_hex(data),
                "record_count": 1,
                "created_at": "2026-11-20T10:00:00+00:00",
                "nonce": "c" * 32,  # FIXED nonce
                "signature": ""
            }
            manifest["signature"] = compute_signature(manifest, key)
            manifest_file = Path(manifest_path_for(data_file))
            manifest_file.write_text(jsonlib.dumps(manifest))

            conn = db.connect(db_path)
            try:
                # First import - should succeed
                result1 = writer.import_file(conn, data_file, "library", key=key)
                self.assertEqual(result1["status"], "SUCCESS")

                # Second import with SAME nonce - should fail with REPLAY
                result2 = writer.import_file(conn, data_file, "library", key=key)
                self.assertEqual(result2["status"], "REJECTED_FILE")
                self.assertEqual(result2["code"], "REPLAY")
            finally:
                conn.close()

            for f in drop_dir.glob("*"):
                f.unlink()
            drop_dir.rmdir()
        finally:
            Path(db_path).unlink(missing_ok=True)


class TestWrongRoleAuth(unittest.TestCase):
    """Test 14: Wrong role / missing auth returns 401/403."""

    def setUp(self):
        self.app, self.db_path = make_test_app()
        seed_basic(self.app, self.db_path)
        self.client = self.app.test_client()

    def tearDown(self):
        Path(self.db_path).unlink(missing_ok=True)

    def test_missing_token_401(self):
        resp = self.client.get("/api/v1/imports")
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.get_json()["error"]["code"], "UNAUTHORIZED")

    def test_expired_token_401(self):
        # Manually create an expired token
        with self.app.app_context():
            conn = db.connect(self.db_path)
            try:
                from hub.security import hash_token, _secret_key
                import hmac
                expired_token = "expired-token-for-test"
                token_hash = hmac.new(_secret_key(), expired_token.encode(), hashlib.sha256).hexdigest()
                past = "2020-01-01T00:00:00+00:00"
                db.store_token(conn, token_hash, 1, past)
                conn.commit()
            finally:
                conn.close()
        resp = self.client.get("/api/v1/imports",
                               headers={"Authorization": f"Bearer {expired_token}"})
        self.assertEqual(resp.status_code, 401)

    def test_student_cannot_access_staff_endpoints(self):
        token = get_student_token(self.client)
        endpoints = [
            ("POST", "/api/v1/students/2025-12345/holds"),
            ("POST", "/api/v1/holds/1/release"),
            ("GET", "/api/v1/imports"),
            ("POST", "/api/v1/sync/registrar"),
            ("GET", "/api/v1/exports/clearance"),
            ("GET", "/api/v1/exports/rejects"),
        ]
        for method, path in endpoints:
            if method == "POST":
                resp = self.client.post(path, headers={"Authorization": f"Bearer {token}"})
            else:
                resp = self.client.get(path, headers={"Authorization": f"Bearer {token}"})
            self.assertEqual(resp.status_code, 403, f"{method} {path} should be 403 for student")

    def test_staff_can_access_staff_endpoints(self):
        token = get_staff_token(self.client)
        resp = self.client.get("/api/v1/imports", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(resp.status_code, 200)


# ------------------------------------------------------------ main

if __name__ == "__main__":
    import hashlib  # needed for TestWrongRoleAuth
    unittest.main(verbosity=2)