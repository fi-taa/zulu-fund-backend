"""Cycle 5 tests: final API contract sweep — edge cases found live against
the running server (Dec 3, 2026), validation gaps closed, and the
grace == full-term booking end to end (in-memory demo DB).

Live sweep: 185 checks across every endpoint group (auth, applications,
sizer, products, borrowers, appraisals, loans/schedule, payments, early
warning, dashboard, reports/CSV, settings, users, notifications, audit,
milestones). Everything returned the expected status except the gaps
pinned below; the two sweep "failures" were sweep-script artefacts
(a 1-character milestone title, and a tranche on LN-2001 whose tranches
already total its principal).
"""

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


def _create_application(**overrides):
    body = {
        "applicant_name": "Cycle 5 Tester", "phone": "+251 900 000 005",
        "email": "cycle5.demo@example.et", "monthly_income": 100000,
        "requested_amount": 1000000, "down_payment": 250000,
        "property_value": 1400000, "property_type": "Manufacturing — test plant",
        "location": "Bole, Addis Ababa", "term_years": 5, "annual_rate_pct": 12,
        "grace_years": 1,
    }
    body.update(overrides)
    r = client.post("/api/applications", json=body)
    assert r.status_code == 201, r.text
    return r.json()["application"]


def _approve(app_id, decided_by="Officer"):
    r = client.post("/api/appraisals", json={
        "application_id": app_id, "property_type": "Plant", "location": "Bole",
        "size_sqm": 80, "condition": "Good", "comparables": [],
        "estimated_value": 1400000, "basis": "Comparable sales",
        "valuation_date": "2026-12-03", "confidence": "High", "status": "Done"})
    assert r.status_code == 201, r.text
    verify_all(client, app_id)
    r = client.post(f"/api/applications/{app_id}/decision",
                    json={"outcome": "Approved", "note": "All checks passed",
                          "decided_by": decided_by})
    assert r.status_code == 201, r.text
    return r.json()["application"]


# --- 1. Loan booking: bad start_date is a 422, not a 500 --------------------
# date.fromisoformat raises ValueError; the router maps ValueError to 422,
# and the store now raises a readable message instead of the raw
# "Invalid isoformat string".

def test_book_loan_invalid_start_date_is_422():
    app = _create_application()
    _approve(app["id"])
    for bad in ("not-a-date", "2026-13-45", "2026-02-30", "12/01/2026"):
        r = client.post("/api/loans",
                        json={"application_id": app["id"], "start_date": bad})
        assert r.status_code == 422, (bad, r.text)
        assert "YYYY-MM-DD" in r.json()["detail"]
    # No partial loan was booked by the rejected attempts.
    loans = client.get("/api/loans").json()["loans"]
    assert all(l["application_id"] != app["id"] for l in loans)
    r = client.post("/api/loans",
                    json={"application_id": app["id"], "start_date": "2026-12-01"})
    assert r.status_code == 201, r.text


# --- 2. Grace == full term, booked end to end --------------------------------
# The backend caps grace at term - 1 month so at least one month
# amortises (store._amortisation_rows / create_loan). A 2-year term with
# 2 grace years books 23 interest-only months + 1 amortising month of
# ETB 505,000 (500,000 financed @ 12%: 500,000 + 5,000 interest), the
# balance reaches 0, and the schedule and the sizer agree to the cent.
# Verified live before these tests were written.

def test_grace_equals_full_term_books_with_one_amortising_month():
    app = _create_application(requested_amount=600000, down_payment=100000,
                              property_value=900000, term_years=2,
                              annual_rate_pct=12, grace_years=2)
    _approve(app["id"])
    r = client.post("/api/loans",
                    json={"application_id": app["id"], "start_date": "2026-12-01"})
    assert r.status_code == 201, r.text
    loan = r.json()["loan"]
    assert loan["principal"] == 500000  # financed: 600,000 - 100,000
    assert loan["monthly_payment"] == 505000.0
    assert len(loan["payments"]) == 24
    assert sum(1 for p in loan["payments"] if p["interest_only"]) == 23
    sched = client.get(f"/api/loans/{loan['id']}/schedule").json()
    assert sched["grace_months"] == 23
    assert sched["totals"]["months"] == 24
    assert sched["totals"]["total_paid"] == 620000.0
    assert sched["totals"]["total_interest"] == 120000.0
    assert sched["schedule"][-1]["balance"] == 0
    assert sched["schedule"][-1]["payment"] == 505000.0
    sizer = client.post("/api/sizer/calculate", json={
        "principal": 500000, "annual_rate_pct": 12, "years": 2,
        "grace_years": 2}).json()
    assert sizer["grace_months"] == 23
    assert sizer["monthly_payment"] == 505000.0
    assert sizer["total_cost"] == sched["totals"]["total_paid"]
    assert sizer["total_interest"] == sched["totals"]["total_interest"]


def test_grace_above_term_is_capped_the_same_way():
    # grace_years 9 on a 5-year term: same 59-month cap as grace == term.
    r = client.post("/api/sizer/calculate", json={
        "principal": 900000, "annual_rate_pct": 12, "years": 5, "grace_years": 9})
    assert r.status_code == 200
    assert r.json()["grace_months"] == 59
    assert r.json()["months"] == 60
    app = _create_application(term_years=5, grace_years=9)
    _approve(app["id"])
    r = client.post("/api/loans",
                    json={"application_id": app["id"], "start_date": "2026-12-01"})
    assert r.status_code == 201, r.text
    sched = client.get(f"/api/loans/{r.json()['loan']['id']}/schedule").json()
    assert sched["grace_months"] == 59
    assert sched["schedule"][-1]["balance"] == 0


# --- 3. Financed principal, end to end ---------------------------------------
# Create -> appraise -> decide -> book, then the booked principal, the
# schedule totals, the sizer totals and the audit trail must all agree.
# (The rule itself is pinned in test_cycle4; this pins the whole flow.)

def test_financed_principal_end_to_end():
    app = _create_application()  # 1,000,000 requested, 250,000 down
    _approve(app["id"])
    r = client.post("/api/loans",
                    json={"application_id": app["id"], "start_date": "2026-12-01"})
    assert r.status_code == 201, r.text
    loan = r.json()["loan"]
    assert loan["principal"] == 750000
    assert loan["monthly_payment"] == 19750.38
    assert len(loan["payments"]) == 60
    assert sum(1 for p in loan["payments"] if p["interest_only"]) == 12
    assert round(sum(p["amount"] for p in loan["payments"]), 2) == 1038018.24
    sched = client.get(f"/api/loans/{loan['id']}/schedule").json()
    sizer = client.post("/api/sizer/calculate", json={
        "principal": 750000, "annual_rate_pct": 12, "years": 5,
        "grace_years": 1}).json()
    assert sched["totals"]["total_paid"] == sizer["total_cost"] == 1038018.24
    assert sched["totals"]["total_interest"] == sizer["total_interest"] == 288018.10
    assert sched["monthly_payment"] == sizer["monthly_payment"] == 19750.38
    assert sched["grace_months"] == sizer["grace_months"] == 12
    booked = [e for e in client.get(
        f"/api/loans/{loan['id']}/audit").json()["audit_log"]
        if e["action"] == "Loan booked"]
    assert len(booked) == 1
    assert "ETB 750,000" in booked[0]["note"]
    assert "60 instalments" in booked[0]["note"]
    assert "12 interest-only grace months" in booked[0]["note"]


def test_down_payment_above_request_is_rejected_not_booked():
    # Cycle 21: the floor-at-zero half of the financed rule used to
    # book a zero-principal loan (201, principal 0, monthly 0).
    # Equity above the amount requested is now rejected at create
    # (422) — the frontend's own validation says "otherwise there is
    # nothing to borrow" — so no zero-principal loan is ever created.
    r = client.post("/api/applications", json={
        "applicant_name": "Cycle 5 Tester", "phone": "+251 900 000 005",
        "email": "cycle5.demo@example.et", "monthly_income": 100000,
        "requested_amount": 100000, "down_payment": 150000,
        "property_value": 1400000, "property_type": "Manufacturing — test plant",
        "location": "Bole, Addis Ababa", "term_years": 5, "annual_rate_pct": 12,
        "grace_years": 1})
    assert r.status_code == 422, r.text
    assert "down_payment" in r.json()["detail"]
    assert len(client.get("/api/loans").json()["loans"]) == 4


# --- 4. Appraisal PATCH validation --------------------------------------------

def test_patch_appraisal_rejects_negative_value_and_size():
    app = _create_application()
    apr = client.post("/api/appraisals", json={
        "application_id": app["id"], "property_type": "Plant", "location": "Bole",
        "estimated_value": 1400000, "valuation_date": "2026-12-03",
        "status": "In progress"}).json()["appraisal"]
    r = client.patch(f"/api/appraisals/{apr['id']}", json={"estimated_value": -5000})
    assert r.status_code == 422, r.text
    r = client.patch(f"/api/appraisals/{apr['id']}", json={"estimated_value": 0})
    assert r.status_code == 422, r.text
    r = client.patch(f"/api/appraisals/{apr['id']}", json={"size_sqm": -10})
    assert r.status_code == 422, r.text
    # The stored appraisal is untouched by the rejected patches.
    assert client.get(f"/api/appraisals/{apr['id']}").json()["appraisal"]["estimated_value"] == 1400000
    r = client.patch(f"/api/appraisals/{apr['id']}", json={"estimated_value": 1500000})
    assert r.status_code == 200, r.text


def test_create_appraisal_rejects_negative_size():
    app = _create_application()
    r = client.post("/api/appraisals", json={
        "application_id": app["id"], "property_type": "Plant", "location": "Bole",
        "size_sqm": -1, "estimated_value": 1400000, "valuation_date": "2026-12-03",
        "status": "In progress"})
    assert r.status_code == 422, r.text


# --- 5. Product validation -----------------------------------------------------

@pytest.mark.parametrize("patch", [
    {"max_ltv_pct": 150}, {"max_ltv_pct": -1}, {"max_amount": -1},
    {"max_amount": 0}, {"max_term_years": 0}, {"max_term_years": 31},
    {"equity_pct": -5}, {"equity_pct": 101}, {"grace_years": -1},
    {"min_rate_pct": -1}, {"max_rate_pct": 101},
    {"min_rate_pct": 20},  # above the stored max_rate_pct 13
    {"max_rate_pct": 5},   # below the stored min_rate_pct 9
])
def test_patch_product_rejects_out_of_range_values(patch):
    r = client.patch("/api/products/PRD-SME", json=patch)
    assert r.status_code == 422, (patch, r.text)


@pytest.mark.parametrize("body", [
    {"name": "Bad Rates", "min_rate_pct": 20, "max_rate_pct": 10},
    {"name": "Bad Grace", "grace_years": -1},
    {"name": "Bad Equity", "equity_pct": -5},
    {"name": "Bad LTV", "max_ltv_pct": 150},
    {"name": "Bad Term", "max_term_years": 0},
    {"name": "Bad Amount", "max_amount": 0},
])
def test_create_product_rejects_invalid_values(body):
    r = client.post("/api/products", json=body)
    assert r.status_code == 422, (body, r.text)


def test_patch_product_valid_change_still_works():
    r = client.patch("/api/products/PRD-SME", json={"max_amount": 6000000})
    assert r.status_code == 200, r.text
    assert r.json()["product"]["max_amount"] == 6000000
    r = client.patch("/api/products/PRD-SME",
                     json={"min_rate_pct": 8, "max_rate_pct": 14})
    assert r.status_code == 200, r.text


# --- 6. Follow-ups need a target ----------------------------------------------

def test_create_follow_up_without_target_is_422():
    r = client.post("/api/follow-ups", json={"text": "Orphan follow-up here"})
    assert r.status_code == 422, r.text
    # With a target it still works, both spellings.
    r = client.post("/api/follow-ups",
                    json={"loan_id": "LN-2001", "text": "Call about missed payment"})
    assert r.status_code == 201, r.text
    r = client.post("/api/follow-ups",
                    json={"application_id": "ZT-1002", "text": "Chase documents"})
    assert r.status_code == 201, r.text


# --- 7. Sizer scenario: down payment above the amount --------------------------

def test_scenario_down_payment_above_amount_finances_zero():
    r = client.post("/api/sizer/scenarios", json={
        "label": "Down exceeds", "amount": 100000, "down_payment": 200000,
        "rate": 12, "years": 5})
    assert r.status_code == 201, r.text
    assert r.json()["scenario"]["monthly_payment"] == 0
    sc_id = r.json()["scenario"]["id"]
    r = client.post(f"/api/sizer/scenarios/{sc_id}/compare", json={
        "principal": 800000, "annual_rate_pct": 10, "years": 5})
    assert r.status_code == 200, r.text
    assert r.json()["saved"]["monthly_payment"] == 0


# --- 8. Contract sweep: every endpoint group answers ---------------------------
# A smoke pin for the Cycle 5 live sweep: each group returns its expected
# status on a representative call, so a future route regression fails here.

def test_every_endpoint_group_answers():
    checks = [
        ("GET", "/health", None, 200),
        ("POST", "/api/auth/login",
         {"email": "officer.demo@zulufund.et", "password": "demo-pass"}, 200),
        ("GET", "/api/auth/me", None, 401),
        ("GET", "/api/auth/providers", None, 200),
        ("GET", "/api/applications", None, 200),
        ("GET", "/api/applications/ZT-1001", None, 200),
        ("POST", "/api/sizer/calculate",
         {"principal": 900000, "annual_rate_pct": 12, "years": 5}, 200),
        ("GET", "/api/sizer/scenarios", None, 200),
        ("GET", "/api/products", None, 200),
        ("GET", "/api/borrowers", None, 200),
        ("GET", "/api/appraisals", None, 200),
        ("GET", "/api/loans", None, 200),
        ("GET", "/api/loans/LN-2001/schedule", None, 200),
        ("GET", "/api/payments", None, 200),
        ("GET", "/api/payments/upcoming", None, 200),
        ("GET", "/api/payments/overdue", None, 200),
        ("GET", "/api/early-warning/watchlist", None, 200),
        ("GET", "/api/early-warning/risk-score/LN-2001", None, 200),
        ("GET", "/api/early-warning/risk-scores", None, 200),
        ("GET", "/api/early-warning/scoring-rules", None, 200),
        ("GET", "/api/alerts", None, 200),
        ("GET", "/api/follow-ups", None, 200),
        ("GET", "/api/dashboard/stats", None, 200),
        ("GET", "/api/dashboard/due-today", None, 200),
        ("GET", "/api/dashboard/pending", None, 200),
        ("GET", "/api/dashboard/at-risk", None, 200),
        ("GET", "/api/reports", None, 200),
        ("GET", "/api/reports/summary", None, 200),
        ("GET", "/api/reports/export/loans.csv", None, 200),
        ("GET", "/api/reports/export/applications.csv", None, 200),
        ("GET", "/api/reports/export/payments.csv", None, 200),
        ("GET", "/api/settings", None, 200),
        ("GET", "/api/users", None, 200),
        ("GET", "/api/notifications", None, 200),
        ("GET", "/api/audit-log", None, 200),
        ("GET", "/api/loans/LN-2001/milestones", None, 200),
        ("GET", "/api/applications/NOPE", None, 404),
        ("GET", "/api/loans/NOPE", None, 404),
        ("GET", "/api/loans/NOPE/schedule", None, 404),
        ("GET", "/api/products/NOPE", None, 404),
        ("GET", "/api/borrowers/NOPE", None, 404),
        ("GET", "/api/appraisals/NOPE", None, 404),
        ("GET", "/api/payments/NOPE", None, 404),
        ("GET", "/api/early-warning/risk-score/NOPE", None, 404),
        ("GET", "/api/alerts/NOPE", None, 404),
        ("GET", "/api/reports/NOPE", None, 404),
        ("GET", "/api/users/NOPE", None, 404),
        ("GET", "/api/notifications/NOPE/read", None, 405),
        ("GET", "/api/audit-log/NOPE", None, 404),
        ("GET", "/api/milestones/NOPE", None, 404),
    ]
    for method, path, body, expected in checks:
        r = client.request(method, path, json=body) if body else client.request(method, path)
        assert r.status_code == expected, (method, path, r.status_code, r.text[:200])
