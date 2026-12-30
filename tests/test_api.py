"""Smoke tests for the Zulu Fund FastAPI backend (in-memory demo DB)."""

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


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_list_applications():
    r = client.get("/api/applications")
    assert r.status_code == 200
    assert len(r.json()["applications"]) == 6


def test_get_application_404():
    assert client.get("/api/applications/NOPE").status_code == 404


def test_decision_blocked_until_appraisal_done():
    # ZT-1002's appraisal APR-02 is "In progress" -> 422.
    r = client.post("/api/applications/ZT-1002/decision",
                    json={"outcome": "Approved", "note": "Looks fine", "decided_by": "Officer"})
    assert r.status_code == 422


def test_decision_succeeds_when_appraisal_done():
    # ZT-1001's appraisal APR-01 is "Done".
    verify_all(client, "ZT-1001")
    r = client.post("/api/applications/ZT-1001/decision",
                    json={"outcome": "Approved", "note": "All checks passed", "decided_by": "Officer"})
    assert r.status_code == 201
    assert r.json()["application"]["status"] == "Decided"
    # Second decision is a conflict.
    r2 = client.post("/api/applications/ZT-1001/decision",
                     json={"outcome": "Approved", "note": "Again", "decided_by": "Officer"})
    assert r2.status_code == 409


def test_mark_payment():
    r = client.post("/api/loans/LN-2001/payments",
                    json={"payment_id": "LN-2001-P2", "status": "Paid"})
    assert r.status_code == 200
    payments = {p["id"]: p for p in r.json()["loan"]["payments"]}
    assert payments["LN-2001-P2"]["status"] == "Paid"


def test_list_loans_and_appraisals():
    assert len(client.get("/api/loans").json()["loans"]) == 4
    assert len(client.get("/api/appraisals").json()["appraisals"]) == 3


def test_full_flow_create_appraise_decide_book():
    # 1. Create an application.
    r = client.post("/api/applications", json={
        "applicant_name": "Test Flow", "phone": "+251 900 000 000", "email": "flow.demo@example.et",
        "monthly_income": 100000, "requested_amount": 500000, "down_payment": 100000,
        "property_value": 700000, "property_type": "Apartment", "location": "Bole, Addis Ababa",
        "term_years": 10, "annual_rate_pct": 12})
    assert r.status_code == 201, r.text
    app_id = r.json()["application"]["id"]
    assert r.json()["application"]["status"] == "New"
    # 2. Decision is blocked (no appraisal yet, approval path).
    assert client.post(f"/api/applications/{app_id}/decision",
                       json={"outcome": "Approved", "note": "Too early", "decided_by": "Officer"}).status_code == 422
    # 3. Create + complete an appraisal.
    r = client.post("/api/appraisals", json={
        "application_id": app_id, "property_type": "Apartment", "location": "Bole, Addis Ababa",
        "size_sqm": 80, "condition": "Good", "comparables": [],
        "estimated_value": 700000, "basis": "Comparable sales",
        "valuation_date": "2026-12-03", "confidence": "High", "status": "Done"})
    assert r.status_code == 201, r.text
    # 4. Approve, then book the loan.
    verify_all(client, app_id)
    r = client.post(f"/api/applications/{app_id}/decision",
                    json={"outcome": "Approved", "note": "All checks passed", "decided_by": "Officer"})
    assert r.status_code == 201, r.text
    r = client.post("/api/loans", json={"application_id": app_id})
    assert r.status_code == 201, r.text
    loan = r.json()["loan"]
    assert loan["borrower_name"] == "Test Flow"
    # Full-term schedule: a 10-year loan has 120 instalments, not 12.
    assert len(loan["payments"]) == 120
    assert loan["payments"][0]["status"] == "Due"


def test_expanded_endpoints_count_and_shape():
    r = client.get("/openapi.json")
    assert r.status_code == 200
    paths = r.json()["paths"]
    ops = sum(len(v) for v in paths.values())
    assert ops >= 50, f"only {ops} operations"
    for path in ["/api/auth/login", "/api/sizer/calculate", "/api/products",
                 "/api/borrowers", "/api/payments", "/api/early-warning/watchlist",
                 "/api/alerts", "/api/dashboard/stats", "/api/reports/summary",
                 "/api/settings", "/api/users", "/api/notifications"]:
        assert path in paths, path


def test_sizer_and_products():
    r = client.post("/api/sizer/calculate", json={"principal": 1000000, "annual_rate_pct": 12, "years": 10})
    assert r.status_code == 200
    assert abs(r.json()["monthly_payment"] - 14347.09) < 1
    r = client.post("/api/products/PRD-PROJECT/rules-check", json={
        "product_id": "PRD-PROJECT", "loan_amount": 900000, "property_value": 1500000,
        "term_years": 15, "monthly_income": 85000, "annual_rate_pct": 11})
    assert r.status_code == 200
    assert r.json()["passed"] is True


def test_dashboard_and_payments():
    stats = client.get("/api/dashboard/stats").json()
    assert stats["total_loans"] == 4
    assert stats["loans_at_risk"] == 2
    overdue = client.get("/api/payments/overdue").json()["payments"]
    assert len(overdue) == 3  # 1 missed on LN-2002 + 2 on LN-2004
