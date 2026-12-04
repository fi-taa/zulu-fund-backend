"""Cycle 4 tests: schedule/sizer contract (exact agreement with the
frontend's loan maths), audit-trail completeness, and the principal rule
(in-memory demo DB).

Expected schedule/sizer figures are the frontend's own numbers, computed
with src/lib/loan-math.ts (amortizationSchedule + scheduleTotals) and
checked live against the running server before these tests were written:
LN-2001 1,100,000 @ 12% / 15y / 1y grace -> 13,545.72 post-grace,
11,000 interest-only, totals 2,407,680.96 / 1,307,681.78.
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


def _create_application(**overrides):
    body = {
        "applicant_name": "Cycle 4 Tester", "phone": "+251 900 000 004",
        "email": "cycle4.demo@example.et", "monthly_income": 100000,
        "requested_amount": 600000, "down_payment": 150000,
        "property_value": 800000, "property_type": "Manufacturing — test plant",
        "location": "Bole, Addis Ababa", "term_years": 10, "annual_rate_pct": 12,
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
        "estimated_value": 800000, "basis": "Comparable sales",
        "valuation_date": "2026-12-03", "confidence": "High", "status": "Done"})
    assert r.status_code == 201, r.text
    r = client.post(f"/api/applications/{app_id}/decision",
                    json={"outcome": "Approved", "note": "All checks passed",
                          "decided_by": decided_by})
    assert r.status_code == 201, r.text
    return r.json()["application"]


def _approve_and_book(app_id, start_date="2026-12-01"):
    _approve(app_id)
    r = client.post("/api/loans", json={"application_id": app_id, "start_date": start_date})
    assert r.status_code == 201, r.text
    return r.json()["loan"]


def _audit(entity_type, entity_id, action_substr=""):
    entries = client.get("/api/audit-log", params={
        "entity_type": entity_type, "entity_id": entity_id}).json()["audit_log"]
    if action_substr:
        entries = [e for e in entries if action_substr in e["action"]]
    return entries


# --- 1. Schedule endpoint contract -----------------------------------------
# The frontend has no getLoanSchedule caller yet (Cycle 4); these pin the
# response shape a caller needs: every field the loan book / loan detail
# would render, grace months flagged interest_only, totals that match the
# frontend's own scheduleTotals to the cent.

def test_schedule_contract_ln2001():
    data = client.get("/api/loans/LN-2001/schedule").json()
    assert set(data) >= {
        "loan_id", "borrower_name", "principal", "annual_rate_pct",
        "term_years", "start_date", "grace_years", "grace_months",
        "monthly_payment", "grace_interest_only", "schedule", "totals",
        "payments", "disbursement_stage"}
    assert data["loan_id"] == "LN-2001"
    assert data["principal"] == 1100000
    assert data["grace_years"] == 1 and data["grace_months"] == 12
    assert data["monthly_payment"] == pytest.approx(13545.72, abs=0.01)
    assert data["grace_interest_only"] == pytest.approx(11000, abs=0.01)
    rows = data["schedule"]
    assert len(rows) == 180
    assert set(rows[0]) >= {"month", "due_date", "payment", "principal",
                            "interest", "balance", "interest_only"}
    # Grace months: interest-only, no principal repaid, balance unmoved.
    assert all(r["interest_only"] for r in rows[:12])
    assert all(r["payment"] == pytest.approx(11000, abs=0.01) for r in rows[:12])
    assert all(r["principal"] == 0 for r in rows[:12])
    assert all(r["balance"] == pytest.approx(1100000, abs=0.01) for r in rows[:12])
    # First amortising month: post-grace payment, principal starts to fall.
    assert rows[12]["interest_only"] is False
    assert rows[12]["payment"] == pytest.approx(13545.72, abs=0.01)
    assert rows[12]["principal"] > 0
    # Totals are the sums of the rows, and equal the frontend's figures.
    assert data["totals"] == {"total_paid": pytest.approx(2407680.96, abs=0.01),
                              "total_interest": pytest.approx(1307681.78, abs=0.01),
                              "months": 180}
    assert rows[-1]["balance"] == pytest.approx(0, abs=0.01)
    assert rows[-1]["due_date"] == "2041-10-25"


# Frontend scheduleTotals for the other seeded loans (same inputs the
# Cycle 3 agreement sweep verified): principal / total_paid / total_interest.
EXPECTED_SCHEDULE_TOTALS = {
    "LN-2002": (900000, 1969922.16, 1069921.43, 180),
    "LN-2003": (1400000, 3497503.68, 2097504.69, 240),
    "LN-2004": (900000, 1732931.88, 832932.03, 144),
}


def test_schedule_totals_match_frontend_for_all_seeded_loans():
    for loan_id, (principal, paid, interest, months) in EXPECTED_SCHEDULE_TOTALS.items():
        data = client.get(f"/api/loans/{loan_id}/schedule").json()
        assert data["principal"] == principal
        assert data["totals"]["total_paid"] == pytest.approx(paid, abs=0.01)
        assert data["totals"]["total_interest"] == pytest.approx(interest, abs=0.01)
        assert data["totals"]["months"] == months
        assert data["schedule"][-1]["balance"] == pytest.approx(0, abs=0.01)


def test_schedule_unknown_loan_404():
    assert client.get("/api/loans/LN-9999/schedule").status_code == 404


# --- 1b. Sizer contract ------------------------------------------------------
# The frontend's calculateSizer still sends the post-grace term with no
# grace field (Cycle 4: frontend-owned, not yet switched); the backend
# accepts grace_years directly, and both spellings must give the same
# monthly payment, with totals that include the grace interest.

def test_sizer_grace_aware_matches_frontend():
    # Sizer page defaults: ETB 1,000,000 ask, 250,000 down -> 750,000
    # financed, 12%, 15y, 1y grace. Frontend: monthly 9,235.72,
    # grace 7,500, totals 1,641,600.96 / 891,601.27.
    data = client.post("/api/sizer/calculate", json={
        "principal": 750000, "annual_rate_pct": 12, "years": 15,
        "extra_monthly_payment": 0, "grace_years": 1}).json()
    assert data["monthly_payment"] == pytest.approx(9235.72, abs=0.01)
    assert data["grace_months"] == 12
    assert data["grace_interest_only"] == pytest.approx(7500, abs=0.01)
    assert data["months"] == 180
    assert data["total_cost"] == pytest.approx(1641600.96, abs=0.01)
    assert data["total_interest"] == pytest.approx(891601.27, abs=0.01)


def test_sizer_no_grace_matches_frontend():
    # SC-01 basis: 900,000 @ 12% / 15y, no grace. Frontend scheduleTotals:
    # total 1,944,271.80, interest 1,044,272.19.
    data = client.post("/api/sizer/calculate", json={
        "principal": 900000, "annual_rate_pct": 12, "years": 15}).json()
    assert data["monthly_payment"] == pytest.approx(10801.51, abs=0.01)
    assert data["months"] == 180
    assert data["total_cost"] == pytest.approx(1944271.80, abs=0.01)
    assert data["total_interest"] == pytest.approx(1044272.19, abs=0.01)


def test_sizer_totals_equal_schedule_totals_for_same_loan():
    sched = client.get("/api/loans/LN-2001/schedule").json()
    sizer = client.post("/api/sizer/calculate", json={
        "principal": 1100000, "annual_rate_pct": 12, "years": 15,
        "grace_years": 1}).json()
    assert sizer["monthly_payment"] == pytest.approx(sched["monthly_payment"], abs=0.01)
    assert sizer["total_cost"] == pytest.approx(sched["totals"]["total_paid"], abs=0.01)
    assert sizer["total_interest"] == pytest.approx(sched["totals"]["total_interest"], abs=0.01)
    assert sizer["months"] == sched["totals"]["months"]


def test_sizer_post_grace_term_workaround_still_agrees():
    # The frontend's current workaround (send the post-grace term, no
    # grace field) must keep giving the same monthly payment as the
    # grace-aware call — until the frontend switches to grace_years.
    direct = client.post("/api/sizer/calculate", json={
        "principal": 750000, "annual_rate_pct": 12, "years": 15,
        "grace_years": 1}).json()
    workaround = client.post("/api/sizer/calculate", json={
        "principal": 750000, "annual_rate_pct": 12, "years": 14}).json()
    assert workaround["monthly_payment"] == pytest.approx(
        direct["monthly_payment"], abs=0.01)
    # But the workaround's totals exclude the grace interest (90,000).
    assert workaround["total_interest"] == pytest.approx(
        direct["total_interest"] - 90000, abs=0.01)


def test_sizer_scenario_uses_net_of_down_payment():
    # Scenarios carry no grace field, so this is the no-grace payment on
    # the NET financed amount (1,000,000 - 250,000 = 750,000): 9,001.26,
    # not the 10,801.51 the gross 1,000,000 would give, and not the
    # 9,235.72 the grace-aware figure would be.
    r = client.post("/api/sizer/scenarios", json={
        "label": "Cycle 4 net check", "amount": 1000000, "down_payment": 250000,
        "rate": 12, "years": 15, "extra": 0})
    assert r.status_code == 201, r.text
    sc = r.json()["scenario"]
    assert sc["monthly_payment"] == pytest.approx(9001.26, abs=0.01)
    assert sc["monthly_payment"] == pytest.approx(
        client.post("/api/sizer/calculate", json={
            "principal": 750000, "annual_rate_pct": 12, "years": 15}
        ).json()["monthly_payment"], abs=0.01)


# --- 2. Audit trail completeness -------------------------------------------
# Every event in the task list must leave an entry with actor + note +
# old -> new status. (Decision / booking / payment marking were already
# logged; these pin the details field and the Cycle 4 gaps.)

def test_audit_decision_has_actor_note_and_status_change():
    app = _create_application()
    _approve(app["id"], decided_by="Alemayehu")
    entries = _audit("application", app["id"], "Decision: Approved")
    assert len(entries) == 1
    e = entries[0]
    assert e["actor"] == "Alemayehu"
    assert e["note"] == "All checks passed"
    # The application was never submitted, so it goes New -> Decided.
    assert e["details"] == "status: New -> Decided"


def test_audit_loan_booking_logged():
    app = _create_application()
    loan = _approve_and_book(app["id"])
    entries = _audit("loan", loan["id"], "Loan booked")
    assert len(entries) == 1
    assert entries[0]["actor"] == "Officer"
    # Financed principal: 600,000 requested − 150,000 down = 450,000.
    assert "450,000" in entries[0]["note"]


def test_audit_payment_marking_old_to_new():
    app = _create_application()
    loan = _approve_and_book(app["id"])
    pid = loan["payments"][0]["id"]
    r = client.post(f"/api/loans/{loan['id']}/payments", json={
        "payment_id": pid, "status": "Paid", "actor": "Tigist",
        "note": "Cash received at branch."})
    assert r.status_code == 200, r.text
    entries = client.get("/api/audit-log", params={
        "entity_type": "payment", "entity_id": pid}).json()["audit_log"]
    assert len(entries) == 1
    assert entries[0]["actor"] == "Tigist"
    # The officer's note is kept, and the transition is appended to it
    # (it used to be dropped whenever a note was supplied).
    assert entries[0]["note"].startswith("Cash received at branch.")
    assert "Due -> Paid" in entries[0]["note"]


def test_audit_appraisal_completion_both_routes():
    # Via POST /complete.
    app = _create_application()
    r = client.post("/api/appraisals", json={
        "application_id": app["id"], "property_type": "Plant", "location": "Bole",
        "size_sqm": 80, "condition": "Good", "comparables": [],
        "estimated_value": 800000, "basis": "Comparable sales",
        "valuation_date": "2026-12-03", "confidence": "High", "status": "In progress"})
    apr_id = r.json()["appraisal"]["id"]
    assert _audit("appraisal", apr_id, "Appraisal created")
    client.post(f"/api/appraisals/{apr_id}/complete")
    entries = _audit("appraisal", apr_id, "Appraisal completed")
    assert len(entries) == 1
    assert "-> Done" in entries[0]["details"]
    # Via PATCH status -> Done (the bypass Cycle 4 closed).
    app2 = _create_application()
    r = client.post("/api/appraisals", json={
        "application_id": app2["id"], "property_type": "Plant", "location": "Bole",
        "size_sqm": 80, "condition": "Good", "comparables": [],
        "estimated_value": 800000, "basis": "Comparable sales",
        "valuation_date": "2026-12-03", "confidence": "High", "status": "In progress"})
    apr2 = r.json()["appraisal"]["id"]
    client.patch(f"/api/appraisals/{apr2}", json={"status": "Done"})
    entries = _audit("appraisal", apr2, "Appraisal completed")
    assert len(entries) == 1
    assert "In progress -> Done" in entries[0]["details"]


def test_audit_document_toggle_old_to_new_with_actor_and_note():
    app = _create_application()
    r = client.post(f"/api/applications/{app['id']}/documents", json={
        "document_id": "id", "actor": "Selam", "note": "ID verified at branch."})
    assert r.status_code == 200, r.text
    entries = _audit("application", app["id"], "Document id:")
    assert len(entries) == 1
    e = entries[0]
    assert e["actor"] == "Selam"
    assert e["note"] == "ID verified at branch."
    assert "incomplete -> complete" in e["action"]
    assert "application_status:" in e["details"]
    # Toggle back: the entry records the reverse transition.
    client.post(f"/api/applications/{app['id']}/documents", json={"document_id": "id"})
    entries = _audit("application", app["id"], "Document id:")
    assert any("complete -> incomplete" in e["action"] for e in entries)


def test_audit_milestone_transitions_old_to_new():
    app = _create_application()
    loan = _approve_and_book(app["id"])
    r = client.post(f"/api/loans/{loan['id']}/milestones", json={
        "title": "Machinery delivered", "amount_etb": 200000, "note": "Tranche 1"})
    ms = r.json()["milestone"]["id"]
    assert _audit("milestone", ms, "tranche added")
    client.post(f"/api/milestones/{ms}/verify",
                json={"verified_by": "Hana", "note": "Site visit done."})
    entries = _audit("milestone", ms, "verified")
    assert len(entries) == 1
    assert "Pending -> Verified" in entries[0]["note"]
    assert entries[0]["actor"] == "Hana"
    client.post(f"/api/milestones/{ms}/disburse", json={"actor": "Hana"})
    entries = _audit("milestone", ms, "released")
    assert len(entries) == 1
    assert "Verified -> Disbursed" in entries[0]["note"]
    # Reject path on a second tranche.
    r = client.post(f"/api/loans/{loan['id']}/milestones", json={
        "title": "Second tranche", "amount_etb": 100000})
    ms2 = r.json()["milestone"]["id"]
    client.post(f"/api/milestones/{ms2}/reject", json={"actor": "Hana", "note": "Not ready."})
    entries = _audit("milestone", ms2, "rejected")
    assert len(entries) == 1
    assert "Pending -> Rejected" in entries[0]["note"]
    assert entries[0]["actor"] == "Hana"


def test_audit_submit_and_patch_and_delete():
    app = _create_application()
    r = client.post(f"/api/applications/{app['id']}/submit")
    assert r.status_code == 200, r.text
    entries = _audit("application", app["id"], "Application submitted")
    assert len(entries) == 1
    assert "New -> Missing docs" in entries[0]["note"]
    # PATCH changes a financial term: old -> new is audited.
    r = client.patch(f"/api/applications/{app['id']}",
                     json={"monthly_income": 120000, "actor": "Tigist"})
    assert r.status_code == 200, r.text
    entries = _audit("application", app["id"], "Application updated")
    assert len(entries) == 1
    assert entries[0]["actor"] == "Tigist"
    assert "monthly_income: 100000" in entries[0]["note"]
    assert "120000" in entries[0]["note"]
    # A PATCH that changes nothing writes no entry.
    client.patch(f"/api/applications/{app['id']}", json={"monthly_income": 120000})
    assert len(_audit("application", app["id"], "Application updated")) == 1
    # Delete is audited too.
    r = client.delete(f"/api/applications/{app['id']}")
    assert r.status_code == 200, r.text
    entries = _audit("application", app["id"], "Application deleted")
    assert len(entries) == 1
    assert "Cycle 4 Tester" in entries[0]["note"]


# --- 3. Principal rule ---------------------------------------------------------
# Unified rule (Cycle 4, decided with the frontend): booked loan
# principal = FINANCED amount = requested_amount − down_payment.
# create_loan, the seeded loans, the sizer scenarios and the frontend's
# local booking all use this one definition now.

def test_create_loan_books_financed_amount():
    app = _create_application(requested_amount=600000, down_payment=150000)
    loan = _approve_and_book(app["id"])
    assert loan["principal"] == 450000  # financed, NOT the 600,000 gross
    # The monthly payment is computed on the financed principal too:
    # 450,000 over 9 amortising years (10y term, 1y grace) @ 12%.
    assert loan["monthly_payment"] == pytest.approx(6832.90, abs=0.5)
    assert loan["monthly_payment"] == pytest.approx(
        client.post("/api/sizer/calculate", json={
            "principal": 450000, "annual_rate_pct": 12, "years": 10,
            "grace_years": 1}).json()["monthly_payment"], abs=0.01)
    # Grace months are interest-only on the financed amount: 4,500.
    assert all(p["amount"] == pytest.approx(4500, abs=0.01)
               for p in loan["payments"][:12])
    assert all(p["interest_only"] for p in loan["payments"][:12])


def test_create_loan_down_payment_capped_at_zero():
    # Cycle 21: a down payment larger than the request no longer books
    # a zero-principal loan (120 instalments of ETB 0.00). The input
    # is rejected at create (422), and the booking guard refuses any
    # application that reaches booking with nothing to finance — so
    # the financed principal is never negative, and never zero either.
    r = client.post("/api/applications", json={
        "applicant_name": "Cycle 4 Tester", "phone": "+251 900 000 004",
        "email": "cycle4.demo@example.et", "monthly_income": 100000,
        "requested_amount": 100000, "down_payment": 150000,
        "property_value": 800000, "property_type": "Manufacturing — test plant",
        "location": "Bole, Addis Ababa", "term_years": 10, "annual_rate_pct": 12,
        "grace_years": 1})
    assert r.status_code == 422, r.text
    assert "down_payment" in r.json()["detail"]
    # down == requested still creates, but booking it refuses: there
    # is nothing to borrow.
    app = _create_application(requested_amount=100000, down_payment=100000)
    _approve(app["id"])
    r = client.post("/api/loans",
                    json={"application_id": app["id"], "start_date": "2026-12-01"})
    assert r.status_code == 422, r.text
    assert "Nothing to borrow" in r.json()["detail"]
    assert len(client.get("/api/loans").json()["loans"]) == 4


def test_seeded_loans_are_financed_of_their_applications():
    apps = {a["id"]: a for a in client.get("/api/applications").json()["applications"]}
    loans = {l["id"]: l for l in client.get("/api/loans").json()["loans"]}
    # Each seeded loan equals its application's requested − down payment.
    assert loans["LN-2001"]["principal"] == 1100000
    assert loans["LN-2001"]["principal"] == apps["ZT-1006"]["requested_amount"] - apps["ZT-1006"]["down_payment"]
    assert loans["LN-2002"]["principal"] == 900000
    assert loans["LN-2002"]["principal"] == apps["ZT-1001"]["requested_amount"] - apps["ZT-1001"]["down_payment"]
    assert loans["LN-2003"]["principal"] == 1400000
    assert loans["LN-2003"]["principal"] == apps["ZT-1004"]["requested_amount"] - apps["ZT-1004"]["down_payment"]
    # LN-2004 is the historical exception: 900,000 predates ZT-1002
    # (a later top-up request for 880,000) — not re-derived.
    assert loans["LN-2004"]["principal"] == 900000
    assert apps["ZT-1002"]["requested_amount"] == 880000
    # Portfolio total is the sum of the financed principals.
    assert sum(l["principal"] for l in loans.values()) == 4300000
    stats = client.get("/api/dashboard/stats").json()
    assert stats["portfolio_etb"] == 4300000
    # Borrower totals follow the same financed figures.
    borrowers = {b["id"]: b for b in client.get("/api/borrowers").json()["borrowers"]}
    assert borrowers["BR-01"]["total_borrowed"] == 1100000
    assert borrowers["BR-02"]["total_borrowed"] == 900000
    assert borrowers["BR-03"]["total_borrowed"] == 1400000
    assert borrowers["BR-04"]["total_borrowed"] == 900000


def test_ln2001_milestones_rescaled_to_financed_principal():
    listing = client.get("/api/loans/LN-2001/milestones").json()
    assert listing["count"] == 3
    # 600k + 300k + 200k = 1,100,000: tranches sum exactly to the
    # financed principal, so the cap (tranches ≤ principal) holds.
    assert listing["total_planned_etb"] == 1100000
    assert listing["total_disbursed_etb"] == 600000
    assert listing["remaining_etb"] == 500000
    amounts = {m["id"]: m["amount_etb"] for m in listing["milestones"]}
    assert amounts == {"MS-2001-1": 600000, "MS-2001-2": 300000, "MS-2001-3": 200000}
    loan = client.get("/api/loans/LN-2001").json()["loan"]
    assert loan["disbursement_stage"] == (
        "Tranche 1 of 3 disbursed (1 verified, 1 pending) — "
        "ETB 600,000 of ETB 1,100,000")
    # Adding any further tranche would breach the cap.
    r = client.post("/api/loans/LN-2001/milestones",
                    json={"title": "One more", "amount_etb": 1})
    assert r.status_code == 422


def test_seed_reports_use_financed_disbursed():
    reports = {r["id"]: r for r in client.get("/api/reports").json()["reports"]}
    assert reports["RPT-NOV"]["total_disbursed"] == 1100000
    assert reports["RPT-OCT"]["total_disbursed"] == 900000
    assert reports["RPT-Q4"]["total_disbursed"] == 3400000
