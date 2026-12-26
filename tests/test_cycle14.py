"""Cycle 14 tests: booking a loan from an application whose id is
already on a PRIOR loan (in-memory demo DB).

The bug (found by Cycle 13 frontend work): POST /api/loans for
ZT-1001 returned 422 "A loan already exists for this application"
because create_loan rejected ANY existing loan sharing the
application id. But LN-2002 (start 2026-10-01) predates ZT-1001
(created 2026-11-20) — it is Abebe's prior loan, not a booking of
this application. Same shape for ZT-1002 / LN-2004 (start 2026-08-01,
created 2026-11-28).

The rule (Cycle 14, mirroring the frontend's loanBookedFromApplication
in src/lib/rules.ts): a loan counts as booked FROM an application only
when its start date is on or after the application's created date. A
loan starting before the application was created is prior history and
must NOT block booking; booking twice for the same application still
422s, because the first booking's start is on/after the created date.
"""

import datetime
import os

os.environ["ZULU_FUND_DB"] = ":memory:"

import pytest
from fastapi.testclient import TestClient

from main import app
from tests.evidence import verify_all
from zulufund import store

client = TestClient(app)


@pytest.fixture(autouse=True)
def _fresh_demo_db():
    store.reset_demo()
    yield


def _approve(app_id, decided_by="Officer"):
    verify_all(client, app_id)
    r = client.post(f"/api/applications/{app_id}/decision",
                    json={"outcome": "Approved", "note": "All checks passed",
                          "decided_by": decided_by})
    assert r.status_code == 201, r.text
    return r.json()["application"]


def _create_application(**overrides):
    body = {
        "applicant_name": "Cycle 14 Tester", "phone": "+251 900 000 014",
        "email": "cycle14.demo@example.et", "monthly_income": 100000,
        "requested_amount": 600000, "down_payment": 150000,
        "property_value": 800000, "property_type": "Manufacturing — test plant",
        "location": "Bole, Addis Ababa", "term_years": 10, "annual_rate_pct": 12,
        "grace_years": 1,
    }
    body.update(overrides)
    r = client.post("/api/applications", json=body)
    assert r.status_code == 201, r.text
    return r.json()["application"]


def _approve_fresh(app_id):
    r = client.post("/api/appraisals", json={
        "application_id": app_id, "property_type": "Plant", "location": "Bole",
        "size_sqm": 80, "condition": "Good", "comparables": [],
        "estimated_value": 800000, "basis": "Comparable sales",
        "valuation_date": "2026-12-03", "confidence": "High", "status": "Done"})
    assert r.status_code == 201, r.text
    return _approve(app_id)


def _sizer_monthly(principal, rate, years, grace_years):
    r = client.post("/api/sizer/calculate", json={
        "principal": principal, "annual_rate_pct": rate, "years": years,
        "grace_years": grace_years})
    assert r.status_code == 200, r.text
    return r.json()["monthly_payment"]


def _book(app_id, start_date=None):
    body = {"application_id": app_id}
    if start_date is not None:
        body["start_date"] = start_date
    return client.post("/api/loans", json=body)


# --- 1. Seeded shape: prior loan must not block booking ---------------------

def test_book_zt1001_succeeds_despite_prior_loan_ln2002():
    # ZT-1001 is Ready to decide with a Done appraisal (APR-01).
    _approve("ZT-1001")
    r = _book("ZT-1001", start_date="2026-12-04")
    assert r.status_code == 201, r.text
    loan = r.json()["loan"]
    assert loan["id"] == "LN-2005"
    assert loan["application_id"] == "ZT-1001"
    # Financed principal: 1,200,000 requested − 300,000 down payment.
    assert loan["principal"] == 900000
    assert loan["monthly_payment"] == pytest.approx(
        _sizer_monthly(900000, 12, 15, 1), abs=0.01)
    # Full 15-year schedule: 180 instalments, 12 interest-only grace
    # months at 1% of 900,000, then the post-grace monthly payment.
    assert len(loan["payments"]) == 180
    assert all(p["amount"] == pytest.approx(9000, abs=0.01)
               and p["interest_only"] for p in loan["payments"][:12])
    assert loan["payments"][12]["amount"] == pytest.approx(
        loan["monthly_payment"], abs=0.01)
    assert not loan["payments"][12]["interest_only"]
    # The prior loan is untouched history, still on the book.
    prior = client.get("/api/loans/LN-2002").json()["loan"]
    assert prior["application_id"] == "ZT-1001"
    assert prior["start_date"] == "2026-10-01"
    assert prior["principal"] == 900000


def test_book_zt1002_succeeds_despite_prior_loan_ln2004():
    # ZT-1002's appraisal APR-02 is In progress in the seed, so complete
    # it first — then the approval gate opens and booking must succeed
    # despite LN-2004 (start 2026-08-01, before ZT-1002 was created).
    r = client.post("/api/appraisals/APR-02/complete")
    assert r.status_code == 200, r.text
    _approve("ZT-1002")
    r = _book("ZT-1002", start_date="2026-12-04")
    assert r.status_code == 201, r.text
    loan = r.json()["loan"]
    assert loan["id"] == "LN-2005"
    # Financed principal: 880,000 requested − 220,000 down payment.
    assert loan["principal"] == 660000
    assert loan["monthly_payment"] == pytest.approx(
        _sizer_monthly(660000, 12, 12, 1), abs=0.01)
    assert len(loan["payments"]) == 144
    assert all(p["amount"] == pytest.approx(6600, abs=0.01)
               and p["interest_only"] for p in loan["payments"][:12])
    prior = client.get("/api/loans/LN-2004").json()["loan"]
    assert prior["start_date"] == "2026-08-01"
    assert prior["principal"] == 900000


# --- 2. True duplicates still blocked ----------------------------------------

def test_booking_twice_for_fresh_application_still_422():
    app = _create_application()
    _approve_fresh(app["id"])
    r = _book(app["id"], start_date="2026-12-04")
    assert r.status_code == 201, r.text
    r2 = _book(app["id"], start_date="2026-12-05")
    assert r2.status_code == 422
    assert "already exists" in r2.json()["detail"]


# --- 3. The start-date boundary ----------------------------------------------
# A loan starting before the application date does not block; a loan
# starting on/after it does. Dates are derived from the application's
# own created_at so the test holds whatever day it runs.

def test_loan_starting_before_application_date_does_not_block():
    app = _create_application()
    _approve_fresh(app["id"])
    created = datetime.date.fromisoformat(app["created_at"])
    before = (created - datetime.timedelta(days=1)).isoformat()
    # A booking starting before the application was created is prior
    # history — it books, and it does NOT count as booked-from.
    r = _book(app["id"], start_date=before)
    assert r.status_code == 201, r.text
    # A second booking, starting on/after the created date, still books.
    r2 = _book(app["id"], start_date=created.isoformat())
    assert r2.status_code == 201, r2.text
    # ... but now a loan booked from this application exists, so a
    # third booking is a true duplicate.
    r3 = _book(app["id"], start_date=created.isoformat())
    assert r3.status_code == 422
    assert "already exists" in r3.json()["detail"]


def test_loan_starting_on_application_date_blocks_second_booking():
    app = _create_application()
    _approve_fresh(app["id"])
    # Start == created date counts as booked-from (>= in the rule).
    r = _book(app["id"], start_date=app["created_at"])
    assert r.status_code == 201, r.text
    r2 = _book(app["id"], start_date=app["created_at"])
    assert r2.status_code == 422
    assert "already exists" in r2.json()["detail"]
