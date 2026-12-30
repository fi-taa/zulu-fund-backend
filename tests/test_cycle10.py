"""Cycle 10 tests: decision warnings + loan-note next actions.

Pins the Cycle 9 finding that the approval gate is status-only — an
appraisal below the requested amount still approves, and a loan can be
booked above the LTV cap (93.8% vs 80% in the Cycle 9 live E2E). The
Cycle 10 decision is WARN, not block: the system surfaces the risk on
the application; officers keep full authority.

* ``warnings`` on the Application response is computed on read from
  the linked appraisal and the fund LTV cap: a Done appraisal below
  the requested amount warns with both figures; financed principal
  (requested − down payment) over the appraised value above the cap
  warns with the LTV and the cap. No warning without a linked
  appraisal, while the appraisal is not Done, or when both checks
  pass. Approvals and bookings work exactly as before.
* A loan's embedded notes carry ``nextAction`` from the latest
  follow-up for that loan (where one exists) instead of "". A note
  that already names its own action is never overwritten. The
  follow-ups endpoints are unchanged.
* Root cause found while implementing the note fix: ``FollowUpNote``
  names its field ``nextAction``, but every construction site passed
  ``next_action=`` — Pydantic silently drops the unknown kwarg, so
  every seeded and API-created note stored "". Fixed at the
  construction sites (store + seed); the follow-up backfill covers
  notes that genuinely have no action of their own.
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
        "applicant_name": "Cycle 10 Tester", "phone": "+251 911 000 010",
        "email": "cycle10.demo@example.et", "monthly_income": 60000,
        "requested_amount": 1000000, "down_payment": 250000,
        "property_value": 1250000, "property_type": "Agro-processing plant",
        "location": "Bole, Addis Ababa", "term_years": 10,
        "annual_rate_pct": 12, "sector": "Agro-processing",
        "project_name": "Cycle 10 test", "grace_years": 0,
        "collateral": "Plant lease"}
    body.update(overrides)
    r = client.post("/api/applications", json=body)
    assert r.status_code == 201, r.text
    return r.json()["application"]


def _add_appraisal(app_id, value, status="Done"):
    r = client.post("/api/appraisals", json={
        "application_id": app_id, "property_type": "Plant",
        "location": "Bole, Addis Ababa", "size_sqm": 100,
        "condition": "Good", "comparables": [],
        "estimated_value": value, "basis": "Comparable sales",
        "valuation_date": "2026-12-03", "confidence": "High",
        "status": status})
    assert r.status_code == 201, r.text
    appraisal = r.json()["appraisal"]
    r = client.patch(f"/api/applications/{app_id}",
                     json={"appraisal_id": appraisal["id"]})
    assert r.status_code == 200, r.text
    return appraisal


def _warnings(app_id):
    r = client.get(f"/api/applications/{app_id}")
    assert r.status_code == 200, r.text
    return r.json()["application"]["warnings"]


def test_value_warning_when_appraisal_below_requested():
    app = _create_application(requested_amount=1000000, down_payment=400000)
    _add_appraisal(app["id"], 800000, status="Done")
    # Financed 600,000 / 800,000 = 75% — inside the 80% cap, so only
    # the value warning fires.
    assert _warnings(app["id"]) == [
        "Appraised value (ETB 800,000) is below the requested amount (ETB 1,000,000)"]


def test_ltv_warning_when_financed_above_cap():
    app = _create_application(requested_amount=1000000, down_payment=100000)
    _add_appraisal(app["id"], 1100000, status="Done")
    # Value is fine (1,100,000 >= 1,000,000) but financed 900,000 /
    # 1,100,000 = 81.8% exceeds the 80% cap.
    assert _warnings(app["id"]) == [
        "Loan-to-value against the appraised value is 81.8%, above the product cap of 80%"]


def test_cycle9_scenario_carries_both_warnings():
    # The Cycle 9 live E2E: appraisal ETB 800,000 vs requested
    # ETB 1,000,000, booked principal ETB 750,000, LTV 93.8% vs 80%.
    app = _create_application(requested_amount=1000000, down_payment=250000)
    _add_appraisal(app["id"], 800000, status="Done")
    assert _warnings(app["id"]) == [
        "Appraised value (ETB 800,000) is below the requested amount (ETB 1,000,000)",
        "Loan-to-value against the appraised value is 93.8%, above the product cap of 80%"]
    # Warnings also ride on the list endpoint.
    listed = {a["id"]: a for a in client.get("/api/applications").json()["applications"]}
    assert listed[app["id"]]["warnings"] == _warnings(app["id"])


def test_no_warnings_without_done_appraisal_or_when_passing():
    # No appraisal at all.
    app = _create_application(requested_amount=1000000, down_payment=250000)
    assert _warnings(app["id"]) == []
    assert app["warnings"] == []  # create response carries the field

    # Appraisal below the requested amount but still in progress:
    # no warning until it is Done.
    _add_appraisal(app["id"], 800000, status="In progress")
    assert _warnings(app["id"]) == []

    # Done appraisal that passes both checks: value covers the request
    # and financed 480,000 / 750,000 = 64% is inside the cap.
    passing = _create_application(requested_amount=600000, down_payment=120000)
    _add_appraisal(passing["id"], 750000, status="Done")
    assert _warnings(passing["id"]) == []

    # Seeded: ZT-1001 has a Done appraisal above the request (LTV 60%);
    # ZT-1002's appraisal is still In progress.
    assert _warnings("ZT-1001") == []
    assert _warnings("ZT-1002") == []


def test_ltv_cap_comes_from_fund_settings():
    # Applications carry no product link, so the cap is the fund-wide
    # LTV cap in settings (seed 80%). Lowering it to 70% pulls the
    # 75%-LTV application over the cap.
    app = _create_application(requested_amount=1000000, down_payment=400000)
    _add_appraisal(app["id"], 800000, status="Done")
    assert _warnings(app["id"]) == [
        "Appraised value (ETB 800,000) is below the requested amount (ETB 1,000,000)"]
    r = client.put("/api/settings", json={"max_ltv_pct": 70})
    assert r.status_code == 200, r.text
    assert _warnings(app["id"]) == [
        "Appraised value (ETB 800,000) is below the requested amount (ETB 1,000,000)",
        "Loan-to-value against the appraised value is 75.0%, above the product cap of 70%"]


def test_warnings_do_not_block_decision_or_booking():
    # WARN, not block: the Cycle 9 scenario still approves and books
    # exactly as before — the warnings only surface the risk.
    app = _create_application(requested_amount=1000000, down_payment=250000)
    _add_appraisal(app["id"], 800000, status="Done")
    verify_all(client, app['id'])
    r = client.post(f"/api/applications/{app['id']}/decision",
                    json={"outcome": "Approved",
                          "note": "Approved with warnings noted.",
                          "decided_by": "Officer"})
    assert r.status_code == 201, r.text
    decided = r.json()["application"]
    assert decided["decision"]["outcome"] == "Approved"
    assert decided["warnings"] == [
        "Appraised value (ETB 800,000) is below the requested amount (ETB 1,000,000)",
        "Loan-to-value against the appraised value is 93.8%, above the product cap of 80%"]
    r = client.post("/api/loans", json={"application_id": app["id"]})
    assert r.status_code == 201, r.text
    assert r.json()["loan"]["principal"] == 750000


def test_loan_notes_carry_next_action_from_latest_followup():
    # Seeded: LN-2004's note takes FU-01's action, LN-2002's takes FU-02's.
    r = client.get("/api/loans/LN-2004")
    assert r.status_code == 200, r.text
    assert r.json()["loan"]["notes"][0]["nextAction"] == \
        "Schedule a call this week; discuss a revised plan."
    r = client.get("/api/loans/LN-2002")
    assert r.json()["loan"]["notes"][0]["nextAction"] == \
        "Call again in 7 days if still unpaid."

    # A note added without an action stays empty while the loan has no
    # follow-up, then picks up the latest follow-up's action.
    r = client.post("/api/loans/LN-2001/notes",
                    json={"text": "Borrower missed the November call.",
                          "author": "Officer"})
    assert r.status_code == 201, r.text
    loan = client.get("/api/loans/LN-2001").json()["loan"]
    assert loan["notes"][0]["nextAction"] == ""
    r = client.post("/api/follow-ups", json={
        "loan_id": "LN-2001", "text": "Chase the missed instalment.",
        "next_action": "Call the borrower this week."})
    assert r.status_code == 201, r.text
    loan = client.get("/api/loans/LN-2001").json()["loan"]
    assert loan["notes"][0]["nextAction"] == "Call the borrower this week."
    r = client.post("/api/follow-ups", json={
        "loan_id": "LN-2001", "text": "Still no answer.",
        "next_action": "Escalate to collections."})
    assert r.status_code == 201, r.text
    loan = client.get("/api/loans/LN-2001").json()["loan"]
    assert loan["notes"][0]["nextAction"] == "Escalate to collections."

    # A note that names its own action keeps it — the backfill never
    # overwrites an explicit action.
    r = client.post("/api/loans/LN-2003/notes",
                    json={"text": "Plant expansion on track.",
                          "next_action": "Call the borrower on Monday.",
                          "author": "Officer"})
    assert r.status_code == 201, r.text
    loan = client.get("/api/loans/LN-2003").json()["loan"]
    assert loan["notes"][0]["nextAction"] == "Call the borrower on Monday."
    # Same for application notes (same constructor fix).
    r = client.post("/api/applications/ZT-1001/notes",
                    json={"text": "Re-checked the mill lease.",
                          "next_action": "Check LN-2002 history before deciding.",
                          "author": "Officer"})
    assert r.status_code == 201, r.text
    notes = client.get("/api/applications/ZT-1001").json()["application"]["notes"]
    assert notes[-1]["nextAction"] == "Check LN-2002 history before deciding."
