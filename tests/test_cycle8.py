"""Cycle 8 tests: final live end-to-end flow, pinned in-process.

Mirrors the live HTTP end-to-end run against uvicorn on :8001
(``ZULU_FUND_DB=:memory:``, Dec 4, 2026, 76/76 checks passed):
create application -> approval blocked (422, no appraisal) -> all five
documents complete -> submit -> appraise (In progress) -> link ->
approval still blocked until Done (422) -> complete -> decide Approved
-> duplicate decision 409 -> book loan (financed principal, grace-aware
schedule == sizer to the cent) -> milestone verify -> disburse (+
disburse-before-verify / over-cap guards) -> mark a payment Missed ->
Amber / risk 30 Medium -> second Missed -> Red / 60 High -> catch-up
-> back to Amber / 30 -> live CSV exports contain the new records ->
audit trail + dashboard reflect the flow.

No backend bug was found by that live run; this file exists so the
whole chain is guarded by one test instead of only by its pieces
(scattered across test_cycle1/4/5).
"""

import os

os.environ["ZULU_FUND_DB"] = ":memory:"

import pytest
from fastapi.testclient import TestClient

from main import app
from zulufund import store

client = TestClient(app)


@pytest.fixture(autouse=True)
def _fresh_demo_db():
    store.reset_demo()
    yield


def _create_application():
    r = client.post("/api/applications", json={
        "applicant_name": "Cycle 8 E2E Tester", "phone": "+251 911 000 008",
        "email": "cycle8.demo@example.et", "monthly_income": 120000,
        "requested_amount": 1200000, "down_payment": 300000,
        "property_value": 1600000, "property_type": "Manufacturing plant",
        "location": "Bole, Addis Ababa", "term_years": 10,
        "annual_rate_pct": 12, "sector": "Manufacturing",
        "project_name": "Cycle 8 test plant", "grace_years": 1,
        "collateral": "Plant and machinery",
        "milestones": ["Machinery delivered", "Production started"]})
    assert r.status_code == 201, r.text
    return r.json()["application"]


def test_full_end_to_end_flow():
    assert client.get("/health").json()["db"]["applications"] == 6

    # Sizer pre-check for the terms about to be booked.
    sizer = client.post("/api/sizer/calculate", json={
        "principal": 900000, "annual_rate_pct": 12, "years": 10,
        "grace_years": 1}).json()
    assert sizer["grace_months"] == 12
    assert sizer["grace_interest_only"] == 9000.0
    assert sizer["monthly_payment"] == 13665.81
    assert sizer["total_cost"] == 1583907.48

    app = _create_application()
    app_id = app["id"]
    assert app_id == "ZT-1007"
    assert app["status"] == "New"
    assert len(app["documents"]) == 5

    # Approval blocked with no appraisal at all.
    r = client.post(f"/api/applications/{app_id}/decision",
                    json={"outcome": "Approved", "note": "Too early"})
    assert r.status_code == 422, r.text

    # All five documents complete -> Ready to decide.
    for doc in ["id", "income", "bank", "title", "photo"]:
        r = client.post(f"/api/applications/{app_id}/documents",
                        json={"document_id": doc})
        assert r.status_code == 200, r.text
    assert r.json()["application"]["status"] == "Ready to decide"
    assert client.post(f"/api/applications/{app_id}/submit").json()[
        "application"]["status"] == "Ready to decide"

    # Appraise, link, still blocked until Done, then complete.
    apr = client.post("/api/appraisals", json={
        "application_id": app_id, "property_type": "Manufacturing plant",
        "location": "Bole, Addis Ababa", "size_sqm": 120,
        "condition": "Good", "comparables": [],
        "estimated_value": 1600000, "basis": "Comparable sales",
        "valuation_date": "2026-12-03", "confidence": "High",
        "status": "In progress"}).json()["appraisal"]
    assert client.post(f"/api/appraisals/{apr['id']}/comparables",
                       json={"address": "Bole", "sale_date": "2026-10-15",
                             "price": 1550000, "distance_km": 1.2}
                       ).status_code == 201
    assert client.patch(f"/api/applications/{app_id}",
                        json={"appraisal_id": apr["id"]}).json()[
        "application"]["appraisal_id"] == apr["id"]
    assert client.post(f"/api/applications/{app_id}/decision",
                       json={"outcome": "Approved", "note": "Too early"}
                       ).status_code == 422
    assert client.post(f"/api/appraisals/{apr['id']}/complete").json()[
        "appraisal"]["status"] == "Done"

    # Decide Approved; duplicate decision is 409.
    decided = client.post(f"/api/applications/{app_id}/decision",
                          json={"outcome": "Approved",
                                "note": "Appraisal Done at ETB 1,600,000.",
                                "decided_by": "Officer"})
    assert decided.status_code == 201, decided.text
    assert decided.json()["application"]["decision"]["outcome"] == "Approved"
    assert client.post(f"/api/applications/{app_id}/decision",
                       json={"outcome": "Approved", "note": "Duplicate"}
                       ).status_code == 409

    # Book: financed principal, grace-aware, schedule == sizer.
    # Cycle 14: the booking starts on the application's created date,
    # so it counts as booked FROM this application — a second booking
    # is a true duplicate and must 422. (A hardcoded 2026-12-01 start
    # predates the application, which the Cycle 14 rule treats as a
    # prior loan that does not block booking.)
    r = client.post("/api/loans", json={"application_id": app_id,
                                        "start_date": app["created_at"]})
    assert r.status_code == 201, r.text
    loan = r.json()["loan"]
    loan_id = loan["id"]
    assert loan["principal"] == 900000
    assert loan["monthly_payment"] == sizer["monthly_payment"] == 13665.81
    assert len(loan["payments"]) == 120
    assert sum(1 for p in loan["payments"] if p["interest_only"]) == 12
    assert loan["payments"][0]["amount"] == 9000.0
    assert loan["payments"][0]["due_date"] == app["created_at"]
    assert client.post("/api/loans", json={"application_id": app_id}
                       ).status_code == 422
    sched = client.get(f"/api/loans/{loan_id}/schedule").json()
    assert sched["totals"]["total_paid"] == sizer["total_cost"]
    assert sched["totals"]["total_interest"] == sizer["total_interest"]
    assert sched["schedule"][-1]["balance"] == 0

    # Milestone: verify -> disburse, with the state-machine guards.
    ms = client.post(f"/api/loans/{loan_id}/milestones",
                     json={"title": "Machinery delivered",
                           "amount_etb": 400000,
                           "due_date": "2027-01-15"}).json()["milestone"]
    assert client.post(f"/api/milestones/{ms['id']}/disburse",
                       json={"actor": "Officer"}).status_code == 422
    assert client.post(f"/api/milestones/{ms['id']}/verify",
                       json={"verified_by": "Officer Amina"}).json()[
        "milestone"]["status"] == "Verified"
    assert client.post(f"/api/milestones/{ms['id']}/verify",
                       json={"verified_by": "Officer Amina"}).status_code == 422
    assert client.post(f"/api/milestones/{ms['id']}/disburse",
                       json={"actor": "Officer"}).json()[
        "milestone"]["status"] == "Disbursed"
    totals = client.get(f"/api/loans/{loan_id}/milestones").json()
    assert totals["total_planned_etb"] == 400000
    assert totals["total_disbursed_etb"] == 400000
    assert "400,000 of ETB 900,000" in client.get(
        f"/api/loans/{loan_id}").json()["loan"]["disbursement_stage"]
    assert client.post(f"/api/loans/{loan_id}/milestones",
                       json={"title": "Over cap tranche",
                             "amount_etb": 600000}).status_code == 422

    # Early warning: 1 missed -> Amber/30, 2nd -> Red/60, catch-up
    # -> back to Amber/30.
    p1, p2 = loan["payments"][0]["id"], loan["payments"][1]["id"]
    marked = client.post(f"/api/loans/{loan_id}/payments",
                         json={"payment_id": p1, "status": "Missed"})
    assert marked.json()["loan"]["watchlist"] == "Amber"
    risk = client.get(f"/api/early-warning/risk-score/{loan_id}").json()
    assert (risk["risk_score"], risk["level"], risk["missed_count"]) == (30, "Medium", 1)
    assert any(l["id"] == loan_id for l in client.get(
        "/api/early-warning/watchlist").json()["watchlist"])
    client.post(f"/api/loans/{loan_id}/payments",
                json={"payment_id": p2, "status": "Missed"})
    risk = client.get(f"/api/early-warning/risk-score/{loan_id}").json()
    assert (risk["risk_score"], risk["level"]) == (60, "High")
    assert client.post(f"/api/loans/{loan_id}/payments",
                       json={"payment_id": p1, "status": "Paid"}).json()[
        "loan"]["watchlist"] == "Amber"
    risk = client.get(f"/api/early-warning/risk-score/{loan_id}").json()
    assert (risk["risk_score"], risk["level"]) == (30, "Medium")

    # Live CSV exports contain the new records.
    assert loan_id in client.get("/api/reports/export/loans.csv").text
    assert app_id in client.get("/api/reports/export/applications.csv").text
    assert p2 in client.get("/api/reports/export/payments.csv").text

    # Audit trail + dashboard reflect the flow.
    actions = [e["action"] for e in client.get(
        f"/api/loans/{loan_id}/audit").json()["audit_log"]]
    assert "Loan booked" in actions
    assert any("marked Missed" in a for a in actions)
    aactions = [e["action"] for e in client.get(
        f"/api/applications/{app_id}/audit").json()["audit_log"]]
    assert any(a.startswith("Decision: Approved") for a in aactions)
    stats = client.get("/api/dashboard/stats").json()
    assert stats["portfolio_etb"] == 5200000
    assert stats["total_loans"] == 5


def test_smoke_script_stops_the_servers_it_starts():
    """Regression test for the smoke.sh cleanup bug (Cycle 8).

    The first version of ``scripts/smoke.sh`` recorded the PID of the
    wrapper subshell (``(cd ... && uvicorn ... & echo $!)`` backgrounds
    the whole ``cd && ...`` list, so ``$!`` is the subshell, not the
    server) and its cleanup killed that already-dead PID, orphaning
    both servers on :8000/:3000. The fix: the subshell ``exec``s the
    server (so ``$!`` IS the server PID, and with ``set -m`` its
    process-group ID), the frontend runs via the ``next`` binary
    directly instead of the ``npm -> sh -> node`` wrapper chain, and
    cleanup kills the whole process group. Pin the fixed shape here
    so a future edit that reintroduces the wrapper-PID pattern fails.
    """
    import pathlib
    script = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "smoke.sh"
    assert script.exists()
    text = script.read_text()
    assert "exec " in text and "uvicorn" in text
    assert 'exec "$ROOT/node_modules/.bin/next" dev' in text
    assert "kill -- -" in text  # group kill, not bare `kill $PID`
    assert "echo $! >" not in text  # no pidfile wrapper-PID pattern
