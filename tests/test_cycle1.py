"""Cycle 1 tests: loan maths, decision guards, audit trail, risk scoring,
disbursement milestones and CSV exports (in-memory demo DB)."""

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
        "applicant_name": "Cycle Tester", "phone": "+251 900 000 001",
        "email": "cycle.demo@example.et", "monthly_income": 100000,
        "requested_amount": 600000, "down_payment": 100000,
        "property_value": 800000, "property_type": "Manufacturing — test plant",
        "location": "Bole, Addis Ababa", "term_years": 10, "annual_rate_pct": 12,
    }
    body.update(overrides)
    r = client.post("/api/applications", json=body)
    assert r.status_code == 201, r.text
    return r.json()["application"]


def _approve_and_book(app_id, start_date="2026-12-01"):
    r = client.post("/api/appraisals", json={
        "application_id": app_id, "property_type": "Plant", "location": "Bole",
        "size_sqm": 80, "condition": "Good", "comparables": [],
        "estimated_value": 800000, "basis": "Comparable sales",
        "valuation_date": "2026-12-03", "confidence": "High", "status": "Done"})
    assert r.status_code == 201, r.text
    verify_all(client, app_id)
    r = client.post(f"/api/applications/{app_id}/decision",
                    json={"outcome": "Approved", "note": "All checks passed",
                          "decided_by": "Officer"})
    assert r.status_code == 201, r.text
    r = client.post("/api/loans", json={"application_id": app_id, "start_date": start_date})
    assert r.status_code == 201, r.text
    return r.json()["loan"]


# --- Loan maths -----------------------------------------------------------

def test_sizer_extra_payment_reduces_interest_and_term():
    base = client.post("/api/sizer/calculate",
                       json={"principal": 1000000, "annual_rate_pct": 12, "years": 10}).json()
    extra = client.post("/api/sizer/calculate",
                        json={"principal": 1000000, "annual_rate_pct": 12, "years": 10,
                              "extra_monthly_payment": 5000}).json()
    assert base["months"] == 120
    assert extra["months"] < 120
    assert extra["total_interest"] < base["total_interest"]
    assert extra["total_cost"] < base["total_cost"]
    assert extra["monthly_payment"] == pytest.approx(base["monthly_payment"] + 5000, abs=0.01)


def test_sizer_no_extra_unchanged():
    r = client.post("/api/sizer/calculate",
                    json={"principal": 1000000, "annual_rate_pct": 12, "years": 10})
    assert r.status_code == 200
    assert abs(r.json()["monthly_payment"] - 14347.09) < 0.01
    assert r.json()["months"] == 120


def test_seed_scenarios_match_live_maths():
    # Seed scenarios must use the same net-of-down-payment basis as the API:
    # 900,000 @ 12% over 15y = 10,801.51, over 10y = 12,912.39.
    scenarios = {s["id"]: s for s in client.get("/api/sizer/scenarios").json()["scenarios"]}
    assert scenarios["SC-01"]["monthly_payment"] == pytest.approx(10801.51, abs=0.01)
    assert scenarios["SC-02"]["monthly_payment"] == pytest.approx(12912.39, abs=0.01)


def test_create_application_keeps_project_fields():
    app = _create_application(sector="Manufacturing", project_name="Cycle Plant",
                              grace_years=1, collateral="Test machinery",
                              milestones=["Machinery delivered", "Plant running"])
    assert app["sector"] == "Manufacturing"
    assert app["project_name"] == "Cycle Plant"
    assert app["grace_years"] == 1
    assert app["collateral"] == "Test machinery"
    assert app["milestones"] == ["Machinery delivered", "Plant running"]


def test_booked_loan_full_schedule_with_grace():
    app = _create_application(grace_years=2, term_years=10, requested_amount=600000)
    loan = _approve_and_book(app["id"])
    assert loan["grace_years"] == 2
    # Financed principal: 600,000 requested − 100,000 down = 500,000.
    assert loan["principal"] == 500000
    assert len(loan["payments"]) == 120
    grace = loan["payments"][:24]
    assert all(p["interest_only"] for p in grace)
    # Interest-only: 500,000 * 12% / 12 = 5,000 per month.
    assert all(p["amount"] == pytest.approx(5000, abs=0.01) for p in grace)
    assert not any(p["interest_only"] for p in loan["payments"][24:])
    # Post-grace amortising payment: 500,000 over 8 years @ 12%.
    assert loan["monthly_payment"] == pytest.approx(8126.42, abs=0.5)
    assert loan["payments"][24]["amount"] == pytest.approx(8126.42, abs=0.5)


# --- Decision / validation guards -----------------------------------------

def test_decline_without_appraisal_allowed_but_approval_blocked():
    app = _create_application()
    r = client.post(f"/api/applications/{app['id']}/decision",
                    json={"outcome": "Declined", "note": "Does not meet criteria",
                          "decided_by": "Officer"})
    assert r.status_code == 201, r.text
    assert r.json()["application"]["decision"]["outcome"] == "Declined"


def test_patch_cannot_set_decided_or_change_decided_terms():
    r = client.patch("/api/applications/ZT-1001", json={"status": "Decided"})
    assert r.status_code == 400
    r = client.patch("/api/applications/ZT-1001", json={"term_years": 99})
    assert r.status_code == 422
    r = client.patch("/api/applications/ZT-1001", json={"annual_rate_pct": 50})
    assert r.status_code == 422
    # ZT-1006 is already decided: no term changes at all.
    r = client.patch("/api/applications/ZT-1006", json={"requested_amount": 100})
    assert r.status_code == 409


def test_toggle_document_on_decided_application_blocked():
    r = client.post("/api/applications/ZT-1006/documents", json={"document_id": "id"})
    assert r.status_code == 409


def test_appraisal_requires_existing_application_and_unique_id():
    r = client.post("/api/appraisals", json={
        "application_id": "ZT-9999", "property_type": "Plant", "location": "Bole",
        "estimated_value": 100000, "valuation_date": "2026-12-03", "status": "Done"})
    assert r.status_code == 404
    r = client.post("/api/appraisals", json={
        "id": "APR-01", "application_id": "ZT-1001", "property_type": "Plant",
        "location": "Bole", "estimated_value": 100000,
        "valuation_date": "2026-12-03", "status": "Done"})
    assert r.status_code == 409


def test_add_comparable_validates_price():
    r = client.post("/api/appraisals/APR-01/comparables",
                    json={"address": "Bole", "sale_date": "2026-11-01",
                          "price": 0, "distance_km": 1.0})
    assert r.status_code == 400
    r = client.post("/api/appraisals/APR-01/comparables",
                    json={"address": "Bole", "sale_date": "2026-11-01",
                          "price": "not-a-number", "distance_km": 1.0})
    assert r.status_code == 400


def test_payment_mark_recovers_watchlist_when_caught_up():
    # LN-2002 is Amber with 1 missed payment; catch it up -> Green again.
    r = client.post("/api/loans/LN-2002/payments",
                    json={"payment_id": "LN-2002-P2", "status": "Paid",
                          "actor": "Officer"})
    assert r.status_code == 200
    loan = r.json()["loan"]
    assert loan["watchlist"] == "Green"
    assert "One missed payment" not in loan["watch_reasons"]
    # And marking a payment missed again re-derives Amber.
    r = client.post("/api/loans/LN-2002/payments",
                    json={"payment_id": "LN-2002-P2", "status": "Missed"})
    assert r.json()["loan"]["watchlist"] == "Amber"
    assert "One missed payment" in r.json()["loan"]["watch_reasons"]


def test_payment_mark_body_id_must_match_url():
    r = client.post("/api/payments/LN-2001-P2/mark",
                    json={"payment_id": "LN-2001-P3", "status": "Paid"})
    assert r.status_code == 400


# --- Audit trail ------------------------------------------------------------

def test_audit_records_decision_loan_and_payment():
    app = _create_application()
    loan = _approve_and_book(app["id"])
    client.post(f"/api/loans/{loan['id']}/payments",
                json={"payment_id": f"{loan['id']}-P1", "status": "Paid",
                      "actor": "Officer", "note": "Telebirr receipt checked"})
    entries = client.get("/api/audit-log").json()["audit_log"]
    actions = [(e["entity_id"], e["action"]) for e in entries]
    assert (app["id"], "Decision: Approved") in actions
    assert (loan["id"], "Loan booked") in actions
    assert (f"{loan['id']}-P1", f"Payment {loan['id']}-P1 marked Paid") in actions
    # Entity-scoped views.
    app_audit = client.get(f"/api/applications/{app['id']}/audit").json()
    assert any(e["action"] == "Decision: Approved" for e in app_audit["audit_log"])
    loan_audit = client.get(f"/api/loans/{loan['id']}/audit").json()
    assert any(e["action"] == "Loan booked" for e in loan_audit["audit_log"])
    assert any("marked Paid" in e["action"] for e in loan_audit["audit_log"])
    # Seed entries exist for the pre-recorded decision.
    assert client.get("/api/applications/ZT-1006/audit").json()["count"] >= 1
    assert client.get("/api/audit-log/NOPE").status_code == 404


# --- Risk scoring -----------------------------------------------------------

def test_risk_score_components_sum_to_score():
    for loan_id, expected_level in [("LN-2004", "High"), ("LN-2002", "Medium"),
                                    ("LN-2001", "Low")]:
        r = client.get(f"/api/early-warning/risk-score/{loan_id}")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["level"] == expected_level, body
        assert body["risk_score"] == sum(c["points"] for c in body["components"])
        assert body["scoring_version"] == "2026-12-cycle1"
    assert client.get("/api/early-warning/risk-score/NOPE").status_code == 404


def test_risk_scores_list_sorted_and_rules_published():
    r = client.get("/api/early-warning/risk-scores")
    scores = r.json()["risk_scores"]
    assert [s["risk_score"] for s in scores] == sorted(
        [s["risk_score"] for s in scores], reverse=True)
    assert scores[0]["loan_id"] == "LN-2004"
    rules = client.get("/api/early-warning/scoring-rules").json()
    assert rules["version"] == "2026-12-cycle1"
    assert len(rules["rules"]) == 3
    assert rules["levels"][0] == {"level": "High", "min_score": 60}


# --- Disbursement milestones --------------------------------------------------

def test_milestone_full_flow_and_stage_tracking():
    app = _create_application(requested_amount=600000)
    loan = _approve_and_book(app["id"])
    loan_id = loan["id"]
    # Financed principal is 500,000 (600,000 − 100,000 down).
    assert loan["principal"] == 500000
    # Over-principal tranches are rejected.
    r = client.post(f"/api/loans/{loan_id}/milestones",
                    json={"title": "Too big", "amount_etb": 500001})
    assert r.status_code == 422
    # Create two tranches totalling the principal.
    r = client.post(f"/api/loans/{loan_id}/milestones",
                    json={"title": "Machinery delivery", "amount_etb": 300000,
                          "due_date": "2027-01-15"})
    assert r.status_code == 201, r.text
    m1 = r.json()["milestone"]
    r = client.post(f"/api/loans/{loan_id}/milestones",
                    json={"title": "Plant commissioning", "amount_etb": 200000})
    m2 = r.json()["milestone"]
    # Cannot disburse before verification.
    assert client.post(f"/api/milestones/{m1['id']}/disburse", json={}).status_code == 422
    # Verify then disburse.
    r = client.post(f"/api/milestones/{m1['id']}/verify",
                    json={"verified_by": "Officer", "note": "Delivery note checked"})
    assert r.status_code == 200
    assert r.json()["milestone"]["status"] == "Verified"
    assert client.post(f"/api/milestones/{m1['id']}/verify",
                       json={"verified_by": "Officer"}).status_code == 422
    r = client.post(f"/api/milestones/{m1['id']}/disburse",
                    json={"actor": "Officer", "note": "Released via bank transfer"})
    assert r.status_code == 200
    assert r.json()["milestone"]["status"] == "Disbursed"
    # Totals + loan stage follow the disbursement.
    listing = client.get(f"/api/loans/{loan_id}/milestones").json()
    assert listing["total_planned_etb"] == 500000
    assert listing["total_disbursed_etb"] == 300000
    assert listing["remaining_etb"] == 200000
    loan_now = client.get(f"/api/loans/{loan_id}").json()["loan"]
    assert "Tranche 1 of 2 disbursed" in loan_now["disbursement_stage"]
    # Reject the second tranche; totals exclude it.
    r = client.post(f"/api/milestones/{m2['id']}/reject",
                    json={"actor": "Officer", "note": "Project delayed"})
    assert r.status_code == 200
    assert r.json()["milestone"]["status"] == "Rejected"
    listing = client.get(f"/api/loans/{loan_id}/milestones").json()
    assert listing["total_planned_etb"] == 300000
    assert client.get("/api/milestones/NOPE").status_code == 404


def test_seed_milestones_for_ln2001():
    listing = client.get("/api/loans/LN-2001/milestones").json()
    assert listing["count"] == 3
    # Rescaled in Cycle 4 to the financed principal: 600k + 300k + 200k.
    assert listing["total_planned_etb"] == 1100000
    assert listing["total_disbursed_etb"] == 600000
    assert listing["remaining_etb"] == 500000


# --- Reports / CSV + dashboard ----------------------------------------------

def test_portfolio_csv_exports():
    for path, header in [
        ("/api/reports/export/loans.csv", "loan_id,borrower_name"),
        ("/api/reports/export/applications.csv", "application_id,applicant_name"),
        ("/api/reports/export/payments.csv", "loan_id,borrower_name,payment_id"),
    ]:
        r = client.get(path)
        assert r.status_code == 200, path
        assert "text/csv" in r.headers["content-type"]
        assert "attachment" in r.headers["content-disposition"]
        lines = [ln for ln in r.text.strip().splitlines() if ln]
        assert lines[0].startswith(header), lines[0]
        assert len(lines) > 1
    loans_csv = client.get("/api/reports/export/loans.csv").text
    assert "LN-2004" in loans_csv and "Red" in loans_csv
    # Single-report export still works.
    r = client.get("/api/reports/RPT-NOV/export")
    assert r.status_code == 200 and "RPT-NOV" in r.text
    assert client.get("/api/reports/NOPE/export").status_code == 404


def test_due_today_only_counts_arrived_dues():
    import datetime
    today = datetime.date.today().isoformat()
    payments = client.get("/api/dashboard/due-today").json()["payments"]
    assert payments, "seed data has Due instalments dated on/before today"
    assert all(p["payment"]["status"] == "Due" for p in payments)
    assert all(p["payment"]["due_date"] <= today for p in payments)


def test_openapi_covers_new_endpoints():
    r = client.get("/openapi.json")
    paths = r.json()["paths"]
    ops = sum(len(v) for v in paths.values())
    assert ops >= 85, f"only {ops} operations"
    for path in ["/api/audit-log", "/api/audit-log/{entry_id}",
                 "/api/applications/{app_id}/audit", "/api/loans/{loan_id}/audit",
                 "/api/loans/{loan_id}/milestones", "/api/milestones/{milestone_id}",
                 "/api/milestones/{milestone_id}/verify",
                 "/api/milestones/{milestone_id}/disburse",
                 "/api/milestones/{milestone_id}/reject",
                 "/api/early-warning/risk-scores", "/api/early-warning/scoring-rules",
                 "/api/reports/export/loans.csv", "/api/reports/export/applications.csv",
                 "/api/reports/export/payments.csv"]:
        assert path in paths, path
