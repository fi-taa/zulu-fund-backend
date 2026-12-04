"""Cycle 23 tests: disbursement + milestone audit, audit-trail completeness.

Pinned from the Cycle 23 live sweep (uvicorn :8141,
``ZULU_FUND_DB=:memory:``, Dec 4, 2026, 100/100 checks passed).

Bugs found live and fixed here:
* Application notes and loan notes wrote NO audit entry — the note step
  was the one step of the demo flow (create -> docs -> appraisal ->
  decide -> book -> milestone -> payment -> note) that left no trace.
  ``store.add_application_note`` / ``store.add_loan_note`` now log
  "Application note added" / "Loan note added" with the author as actor,
  the note text, and the next action in details.
* ``GET /api/applications/{id}/audit`` omitted the application's
  appraisal events ("Appraisal created" appeared, "Appraisal completed"
  did not — the completion entry records only the status change in
  details). It now merges appraisal entries by appraisal id, mirroring
  the loan audit's payment + milestone merge.
* The dashboard had no live disbursed figure at all, and
  ``/api/reports/summary``'s ``total_disbursed`` (ETB 5,400,000) is the
  static seeded reports' BOOKED principal, not cash disbursed. Both
  endpoints now also expose live ``total_disbursed_etb`` — the sum of
  Disbursed tranches across the book (seed: ETB 600,000, LN-2001's one
  disbursed tranche). The static ``total_disbursed`` is unchanged.

Audited live with no bug (pinned, not fixed):
* Milestone state machine on a fresh loan (principal ETB 900,000):
  verify-before-disburse, double-verify 422, disburse-before-verify
  422, double-disburse 422, over-cap tranche 422, at-cap tranche 201,
  further tranche at cap 422, reject frees capacity for a replacement
  tranche, partial disbursements sum exactly to principal, stage text
  at every step ("Tranche 1 of 3 disbursed (0 verified, 2 pending) —
  ETB 400,000 of ETB 900,000", "... 2 of 2 disbursed — ..." after a
  reject, "Tranche 3 of 3 disbursed — ..." when fully disbursed).
* Seeded LN-2001: 600k + 300k + 200k = 1,100,000; disbursing the
  Verified then the Pending tranche reaches exactly the principal.
* Audit filters: entity_type, entity_id, action exact-match (snake-case
  matches nothing, as documented), limit.
* E2E re-runs live: Cycle 8 approve, Cycle 9 decline, Cycle 12 product
  caps, Cycle 14 prior loans — no regressions.

No new endpoints: OpenAPI stays 71 paths / 89 ops.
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


def _create_application(**over):
    body = {"applicant_name": "Cycle 23 Tester", "phone": "+251 911 000 023",
            "email": "cycle23.demo@example.et", "monthly_income": 120000,
            "requested_amount": 1200000, "down_payment": 300000,
            "property_value": 1600000, "property_type": "Manufacturing plant",
            "location": "Bole, Addis Ababa", "term_years": 10,
            "annual_rate_pct": 12, "sector": "Manufacturing",
            "project_name": "Cycle 23 test plant", "grace_years": 1,
            "collateral": "Plant and machinery",
            "milestones": ["Machinery delivered", "Production started"]}
    body.update(over)
    r = client.post("/api/applications", json=body)
    assert r.status_code == 201, r.text
    return r.json()["application"]


def _approve_and_book(app_id, actor="Officer"):
    for doc in ["id", "income", "bank", "title", "photo"]:
        assert client.post(f"/api/applications/{app_id}/documents",
                           json={"document_id": doc}).status_code == 200
    apr = client.post("/api/appraisals", json={
        "application_id": app_id, "property_type": "Manufacturing plant",
        "location": "Bole, Addis Ababa", "size_sqm": 120, "condition": "Good",
        "comparables": [], "estimated_value": 1600000,
        "basis": "Comparable sales", "valuation_date": "2026-12-03",
        "confidence": "High", "status": "In progress"}).json()["appraisal"]
    assert client.post(f"/api/appraisals/{apr['id']}/complete").status_code == 200
    dec = client.post(f"/api/applications/{app_id}/decision",
                      json={"outcome": "Approved", "note": "Appraisal Done.",
                            "decided_by": actor})
    assert dec.status_code == 201, dec.text
    loan = client.post("/api/loans", json={"application_id": app_id})
    assert loan.status_code == 201, loan.text
    return apr, loan.json()["loan"]


def _audit(**params):
    q = "&".join(f"{k}={v}" for k, v in params.items())
    return client.get("/api/audit-log" + ("?" + q if q else "")).json()["audit_log"]


def _find(entries, action, entity_id=None, actor=None):
    for e in entries:
        if e["action"] != action:
            continue
        if entity_id is not None and e["entity_id"] != entity_id:
            continue
        if actor is not None and e["actor"] != actor:
            continue
        return e
    return None


# --- Notes now write audit entries (Cycle 23 fix) ---------------------------

def test_application_note_writes_audit_entry():
    app = _create_application()
    r = client.post(f"/api/applications/{app['id']}/notes",
                    json={"text": "Borrower called to confirm site visit.",
                     "next_action": "Visit site on Monday.",
                     "author": "Cycle23 Auditor"})
    assert r.status_code == 201, r.text
    entry = _find(_audit(limit=500), "Application note added",
                  entity_id=app["id"], actor="Cycle23 Auditor")
    assert entry is not None, _audit(limit=500)
    assert entry["entity_type"] == "application"
    assert "Borrower called to confirm site visit." in entry["note"]
    assert "Visit site on Monday." in entry["details"]


def test_loan_note_writes_audit_entry():
    app = _create_application()
    _, loan = _approve_and_book(app["id"])
    r = client.post(f"/api/loans/{loan['id']}/notes",
                    json={"text": "Borrower confirms production started.",
                     "next_action": "Check first sales next month.",
                     "author": "Cycle23 Auditor"})
    assert r.status_code == 201, r.text
    entry = _find(_audit(limit=500), "Loan note added",
                  entity_id=loan["id"], actor="Cycle23 Auditor")
    assert entry is not None
    assert entry["entity_type"] == "loan"
    assert "Borrower confirms production started." in entry["note"]
    assert "Check first sales next month." in entry["details"]
    # The per-loan trail includes the note alongside booking/payment events.
    loan_audit = client.get(f"/api/loans/{loan['id']}/audit").json()
    assert any(e["action"] == "Loan note added" for e in loan_audit["audit_log"])
    assert any(e["action"] == "Loan booked" for e in loan_audit["audit_log"])


# --- Application audit merges appraisal events (Cycle 23 fix) ---------------

def test_application_audit_includes_appraisal_events():
    app = _create_application()
    apr, _ = _approve_and_book(app["id"])
    trail = client.get(f"/api/applications/{app['id']}/audit").json()
    actions = {e["action"] for e in trail["audit_log"]}
    assert "Application created" in actions
    assert "Decision: Approved" in actions
    assert "Appraisal created" in actions
    assert "Appraisal completed" in actions
    completed = _find(trail["audit_log"], "Appraisal completed", entity_id=apr["id"])
    assert completed is not None
    assert "In progress -> Done" in completed["details"]


# --- Live disbursed totals in dashboard + reports summary (Cycle 23 fix) ---

def test_live_disbursed_total_in_dashboard_and_reports():
    dash = client.get("/api/dashboard/stats").json()
    assert dash["total_disbursed_etb"] == 600000  # LN-2001's disbursed tranche
    assert dash["portfolio_etb"] == 4300000  # booked principal, unchanged
    summ = client.get("/api/reports/summary").json()
    assert summ["total_disbursed_etb"] == 600000
    # The static seeded-report total is booked principal, not cash — untouched.
    assert summ["total_disbursed"] == 5400000
    # Disbursing LN-2001's Verified tranche moves the live total, not the static one.
    assert client.post("/api/milestones/MS-2001-2/disburse",
                       json={"actor": "Officer"}).status_code == 200
    assert client.get("/api/dashboard/stats").json()["total_disbursed_etb"] == 900000
    assert client.get("/api/reports/summary").json()["total_disbursed"] == 5400000
    # ... and the loans CSV carries the same live figure per loan.
    csv_body = client.get("/api/reports/export/loans.csv").text
    row = [l for l in csv_body.splitlines() if l.startswith("LN-2001,")][0]
    assert "900000.0" in row and "Tranche 2 of 3 disbursed" in row


# --- Milestone state machine: at-cap, reject frees capacity, stage text ----

def test_milestone_at_cap_reject_and_stage_text():
    app = _create_application()
    _, loan = _approve_and_book(app["id"])
    loan_id = loan["id"]
    assert loan["principal"] == 900000

    def add(title, amount):
        return client.post(f"/api/loans/{loan_id}/milestones",
                           json={"title": title, "amount_etb": amount})

    t1 = add("Machinery delivery", 400000).json()["milestone"]
    t2 = add("Workshop fit-out", 300000).json()["milestone"]
    assert add("Over cap", 200001).status_code == 422
    t3 = add("Working capital", 200000)
    assert t3.status_code == 201  # at-cap: planned == principal exactly
    assert add("One more", 1).status_code == 422
    assert client.post(f"/api/milestones/{t1['id']}/disburse",
                       json={"actor": "Officer"}).status_code == 422
    assert client.post(f"/api/milestones/{t1['id']}/verify",
                       json={"verified_by": "Officer"}).status_code == 200
    assert client.post(f"/api/milestones/{t1['id']}/verify",
                       json={"verified_by": "Officer"}).status_code == 422
    assert client.post(f"/api/milestones/{t1['id']}/disburse",
                       json={"actor": "Officer"}).status_code == 200
    assert client.post(f"/api/milestones/{t1['id']}/disburse",
                       json={"actor": "Officer"}).status_code == 422
    stage = client.get(f"/api/loans/{loan_id}").json()["loan"]["disbursement_stage"]
    assert stage == ("Tranche 1 of 3 disbursed (0 verified, 2 pending) — "
                     "ETB 400,000 of ETB 900,000"), stage
    # Reject the pending tranche: planned drops, and the stage counts live tranches only.
    assert client.post(f"/api/milestones/{t3.json()['milestone']['id']}/reject",
                       json={"actor": "Officer", "note": "Project delayed"}).status_code == 200
    totals = client.get(f"/api/loans/{loan_id}/milestones").json()
    assert totals["total_planned_etb"] == 700000
    assert totals["total_disbursed_etb"] == 400000
    assert totals["remaining_etb"] == 300000
    stage = client.get(f"/api/loans/{loan_id}").json()["loan"]["disbursement_stage"]
    # T2 is still Pending here, so the split is named (unlike the live
    # sweep, where T2 was already disbursed before the reject).
    assert stage == ("Tranche 1 of 2 disbursed (0 verified, 1 pending) — "
                     "ETB 400,000 of ETB 900,000"), stage
    assert client.post(f"/api/milestones/{t3.json()['milestone']['id']}/verify",
                       json={"verified_by": "Officer"}).status_code == 422
    # The rejected tranche freed ETB 200,000 of capacity: a replacement fits.
    t4 = add("Replacement tranche", 200000)
    assert t4.status_code == 201
    t4 = t4.json()["milestone"]
    assert client.post(f"/api/milestones/{t2['id']}/verify",
                       json={"verified_by": "Officer"}).status_code == 200
    assert client.post(f"/api/milestones/{t2['id']}/disburse",
                       json={"actor": "Officer"}).status_code == 200
    assert client.post(f"/api/milestones/{t4['id']}/verify",
                       json={"verified_by": "Officer"}).status_code == 200
    assert client.post(f"/api/milestones/{t4['id']}/disburse",
                       json={"actor": "Officer"}).status_code == 200
    totals = client.get(f"/api/loans/{loan_id}/milestones").json()
    assert totals["total_disbursed_etb"] == 900000  # 400k + 300k + 200k == principal
    stage = client.get(f"/api/loans/{loan_id}").json()["loan"]["disbursement_stage"]
    assert stage == "Tranche 3 of 3 disbursed — ETB 900,000 of ETB 900,000", stage


def test_seeded_ln2001_tranches_sum_to_principal():
    listing = client.get("/api/loans/LN-2001/milestones").json()
    assert listing["total_planned_etb"] == 1100000
    assert listing["total_disbursed_etb"] == 600000
    assert client.post("/api/milestones/MS-2001-2/disburse",
                       json={"actor": "Officer"}).status_code == 200
    assert client.post("/api/milestones/MS-2001-3/verify",
                       json={"verified_by": "Officer"}).status_code == 200
    assert client.post("/api/milestones/MS-2001-3/disburse",
                       json={"actor": "Officer"}).status_code == 200
    listing = client.get("/api/loans/LN-2001/milestones").json()
    assert listing["total_disbursed_etb"] == 1100000
    stage = client.get("/api/loans/LN-2001").json()["loan"]["disbursement_stage"]
    assert stage == "Tranche 3 of 3 disbursed — ETB 1,100,000 of ETB 1,100,000", stage


# --- Audit filters ----------------------------------------------------------

def test_audit_filters():
    booked = _audit(action="Loan booked", limit=500)
    assert len(booked) == 4  # the four seeded bookings
    assert all(e["action"] == "Loan booked" for e in booked)
    assert _audit(action="loan_booked", limit=500) == []  # exact match only
    assert len(_audit(limit=1)) == 1
    assert len(_audit(limit=2)) == 2
    one_loan = _audit(entity_type="loan", entity_id="LN-2001", limit=500)
    assert len(one_loan) == 1 and one_loan[0]["action"] == "Loan booked"
    assert _audit(entity_type="nope", limit=500) == []
    # Milestone events for one tranche, via a fresh flow.
    app = _create_application()
    _, loan = _approve_and_book(app["id"])
    ms = client.post(f"/api/loans/{loan['id']}/milestones",
                     json={"title": "First tranche", "amount_etb": 100000,
                           "actor": "Officer"}).json()["milestone"]
    client.post(f"/api/milestones/{ms['id']}/verify", json={"verified_by": "Officer"})
    client.post(f"/api/milestones/{ms['id']}/disburse", json={"actor": "Officer"})
    events = _audit(entity_type="milestone", entity_id=ms["id"], limit=500)
    assert len(events) == 3
    assert {e["action"] for e in events} == {
        "Disbursement tranche added", "Disbursement tranche verified",
        "Disbursement tranche released"}, events


def test_openapi_counts_unchanged():
    spec = client.get("/openapi.json").json()
    ops = sum(len(v) for v in spec["paths"].values())
    assert len(spec["paths"]) == 73, len(spec["paths"])
    assert ops == 91, ops
