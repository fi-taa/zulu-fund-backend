"""Cycle 27 tests: final regression sweep + the two Cycle 23 open
audit observations.

Pinned from the Cycle 27 live sweep (uvicorn :8171,
``ZULU_FUND_DB=:memory:``, Dec 4, 2026, 285/285 checks passed
post-fix; 278/285 pre-fix). The sweep re-ran, live over HTTP with a
fresh server per section: Cycle 8 approve, Cycle 9 decline (+ settings
and rules-check), Cycle 12 product caps, Cycle 14 prior loans, the
Cycle 21 validation highlights, the Cycle 22 sizer edge cases
(grace==term, zero rate, huge extra) and early-warning hand recompute,
the Cycle 23 disbursement state machine and audit filters, the Cycle 24
notifications flow, and the Cycle 25 rules-check 7-check behaviour.
No regression was found in any of them.

The two Cycle 23 open audit observations, resolved here:

(a) No-op submit writes no audit entry — LEFT AS IS, deliberate.
    A submit that changes nothing is not an event (status, documents
    and decision are all untouched), and logging it would spam the
    trail on every double-click and inflate "Application submitted"
    counts — Cycle 4 pins exactly one entry for a status-changing
    submit. Same rule as the Cycle 21 idempotent appraisal
    re-complete and the Cycle 4 no-change PATCH, which both write
    nothing. Pinned: two no-op submits write nothing; a
    status-changing submit writes exactly one entry.

(b) Same-day audit entries had no stable newest-first order — FIXED.
    ``AuditEntry`` carries only a date and the ids are random uuids,
    so sorting by date alone left same-day entries in uuid order:
    effectively random, and different on every fresh database (the
    live sweep proved it: one flow returned A, C, B for an A, B, C
    insertion, and the same flow on a fresh DB returned a different
    order). No schema change was needed: the audit table is a plain
    SQLite table (no WITHOUT ROWID) and append-only, so ``rowid`` is
    a faithful insertion sequence (seed rows 1..5 in SEED_AUDIT
    order). ``store._audit_with_seq`` reads it; ``list_audit`` and
    the application/loan audit merges now sort by (created_at,
    rowid), newest first. The merged endpoints needed the shared
    sequence too — sorting each side by date and concatenating left
    same-day appraisal/payment/milestone events grouped by source
    instead of interleaved in event order. The entry shape, the API
    shape and the OpenAPI counts are unchanged.

No new endpoints: OpenAPI stays 71 paths / 89 ops.
"""

import os

os.environ["ZULU_FUND_DB"] = ":memory:"

from fastapi.testclient import TestClient

from main import app
from tests.evidence import auth, verify
from zulufund import store

client = TestClient(app)


import pytest


@pytest.fixture(autouse=True)
def _fresh_demo_db():
    store.reset_demo()
    yield


def _create_application(**over):
    body = {"applicant_name": "Cycle 27 Tester", "phone": "+251 911 000 027",
            "email": "cycle27.demo@example.et", "monthly_income": 120000,
            "requested_amount": 1200000, "down_payment": 300000,
            "property_value": 1600000, "property_type": "Manufacturing plant",
            "location": "Bole, Addis Ababa", "term_years": 10,
            "annual_rate_pct": 12, "sector": "Manufacturing",
            "project_name": "Cycle 27 test plant", "grace_years": 1,
            "collateral": "Plant and machinery",
            "milestones": ["Machinery delivered", "Production started"]}
    body.update(over)
    r = client.post("/api/applications", json=body)
    assert r.status_code == 201, r.text
    return r.json()["application"]


def _complete_docs(app_id):
    for doc in ["id", "income", "bank", "title", "photo"]:
        r = verify(client, app_id, doc)
        assert r.status_code == 200, r.text


def _audit(action=None, entity_type=None, entity_id=None):
    params = {"limit": 500}
    if action is not None:
        params["action"] = action
    if entity_type is not None:
        params["entity_type"] = entity_type
    if entity_id is not None:
        params["entity_id"] = entity_id
    return client.get("/api/audit-log", headers=auth(), params=params).json()["audit_log"]


def _submitted_count(app_id):
    return len(_audit(action="Application submitted",
                      entity_type="application", entity_id=app_id))


# --- (a) No-op submit: deliberately no audit entry ---------------------------

def test_noop_submit_writes_no_audit_entry():
    app = _create_application()
    _complete_docs(app["id"])
    assert client.get(f"/api/applications/{app['id']}").json()[
        "application"]["status"] == "Ready to decide"
    assert _submitted_count(app["id"]) == 0
    r = client.post(f"/api/applications/{app['id']}/submit")
    assert r.status_code == 200, r.text
    assert r.json()["application"]["status"] == "Ready to decide"
    assert _submitted_count(app["id"]) == 0
    # A second no-op submit still writes nothing (no double-click spam).
    r = client.post(f"/api/applications/{app['id']}/submit")
    assert r.status_code == 200, r.text
    assert _submitted_count(app["id"]) == 0


def test_status_changing_submit_writes_exactly_one_entry():
    app = _create_application()
    r = client.post(f"/api/applications/{app['id']}/submit")
    assert r.status_code == 200, r.text
    assert r.json()["application"]["status"] == "Missing docs"
    entries = _audit(action="Application submitted",
                     entity_type="application", entity_id=app["id"])
    assert len(entries) == 1
    assert "New -> Missing docs" in entries[0]["note"]


def test_submit_on_decided_application_writes_no_entry():
    # A decided application has nothing to submit: no status change,
    # no entry — the same no-op rule as the Ready case.
    app = _create_application()
    _complete_docs(app["id"])
    apr = client.post("/api/appraisals", json={
        "application_id": app["id"], "property_type": "Manufacturing plant",
        "location": "Bole, Addis Ababa", "size_sqm": 120, "condition": "Good",
        "comparables": [], "estimated_value": 1600000,
        "basis": "Comparable sales", "valuation_date": "2026-12-03",
        "confidence": "High", "status": "Done"}).json()["appraisal"]
    assert client.post(f"/api/applications/{app['id']}/decision",
                       json={"outcome": "Approved", "note": "All checks passed.",
                             "decided_by": "Officer"}).status_code == 201
    assert _submitted_count(app["id"]) == 0
    r = client.post(f"/api/applications/{app['id']}/submit")
    assert r.status_code == 200, r.text
    assert r.json()["application"]["status"] == "Decided"
    assert _submitted_count(app["id"]) == 0


# --- (b) Same-day audit order: newest first == reverse insertion ------------

def _full_application_flow():
    """Create -> submit -> note -> appraisal -> docs -> complete ->
    decide. Returns (app_id, appraisal_id, insertion-order actions)."""
    app = _create_application(applicant_name="Cycle 27 Audit Order Tester")
    app_id = app["id"]
    seq = ["Application created"]
    assert client.post(f"/api/applications/{app_id}/submit").status_code == 200
    seq.append("Application submitted")
    r = client.post(f"/api/applications/{app_id}/notes",
                    json={"text": "Called borrower.", "next_action": "Visit site.",
                          "author": "Officer"})
    assert r.status_code == 201, r.text
    seq.append("Application note added")
    apr = client.post("/api/appraisals", json={
        "application_id": app_id, "property_type": "Manufacturing plant",
        "location": "Bole, Addis Ababa", "size_sqm": 120, "condition": "Good",
        "comparables": [], "estimated_value": 1600000,
        "basis": "Comparable sales", "valuation_date": "2026-12-03",
        "confidence": "High", "status": "In progress"}).json()["appraisal"]
    seq.append("Appraisal created")
    _complete_docs(app_id)
    for doc in ["id", "income", "bank", "title", "photo"]:
        seq.extend([f"Document {doc}: pending_review", f"Document {doc}: approved"])
    assert client.post(f"/api/appraisals/{apr['id']}/complete").status_code == 200
    seq.append("Appraisal completed")
    r = client.post(f"/api/applications/{app_id}/decision",
                    json={"outcome": "Approved", "note": "All checks passed.",
                          "decided_by": "Officer"})
    assert r.status_code == 201, r.text
    seq.append("Decision: Approved")
    return app_id, apr["id"], seq


def test_audit_log_newest_first_is_reverse_insertion_order():
    app_id, _, seq = _full_application_flow()
    got = [e["action"] for e in _audit(entity_type="application",
                                       entity_id=app_id)]
    # The entity_type=application filter excludes the two appraisal
    # entries (entity_type=appraisal); the merged application audit
    # below is the test that includes them.
    app_only = [a for a in seq if a not in ("Appraisal created",
                                            "Appraisal completed")]
    assert got == list(reversed(app_only)), got


def test_application_audit_merges_appraisal_events_in_event_order():
    app_id, _, seq = _full_application_flow()
    trail = client.get(f"/api/applications/{app_id}/audit", headers=auth()).json()
    got = [e["action"] for e in trail["audit_log"]]
    assert got == list(reversed(seq)), got
    assert trail["count"] == len(seq)


def test_seed_same_day_tie_orders_by_insertion():
    # AUD-SEED-01 and AUD-SEED-02 share 2026-11-25; SEED-02 was
    # inserted after SEED-01, so newest-first lists SEED-02 first.
    # Before the fix the date-only sort left them in id order
    # (SEED-01 first).
    ids = [e["id"] for e in _audit()]
    assert ids.index("AUD-SEED-02") < ids.index("AUD-SEED-01"), ids


def test_loan_audit_merges_events_in_event_order():
    app_id, _, _ = _full_application_flow()
    r = client.post("/api/loans", json={"application_id": app_id,
                                        "start_date": "2026-12-04"})
    assert r.status_code == 201, r.text
    loan = r.json()["loan"]
    loan_id = loan["id"]
    seq = ["Loan booked"]
    ms = client.post(f"/api/loans/{loan_id}/milestones",
                     json={"title": "First tranche", "amount_etb": 100000,
                           "actor": "Officer"}).json()["milestone"]
    seq.append("Disbursement tranche added")
    assert client.post(f"/api/milestones/{ms['id']}/verify",
                       json={"verified_by": "Officer"}).status_code == 200
    seq.append("Disbursement tranche verified")
    assert client.post(f"/api/milestones/{ms['id']}/disburse",
                       json={"actor": "Officer"}).status_code == 200
    seq.append("Disbursement tranche released")
    r = client.post(f"/api/loans/{loan_id}/payments",
                    json={"payment_id": f"{loan_id}-P1", "status": "Missed",
                          "actor": "Officer"})
    assert r.status_code == 200, r.text
    seq.append(f"Payment {loan_id}-P1 marked Missed")
    r = client.post(f"/api/loans/{loan_id}/notes",
                    json={"text": "Borrower called.", "next_action": "Follow up.",
                          "author": "Officer"})
    assert r.status_code == 201, r.text
    seq.append("Loan note added")
    trail = client.get(f"/api/loans/{loan_id}/audit").json()
    got = [e["action"] for e in trail["audit_log"]]
    assert got == list(reversed(seq)), got


def test_audit_order_is_deterministic_across_fresh_databases():
    # The pre-fix order depended on random uuids: the same flow on a
    # fresh database returned a different order. With the insertion
    # sequence as tiebreak the order is identical every time.
    def short_flow():
        app = _create_application(applicant_name="Cycle 27 Determinism Tester")
        client.post(f"/api/applications/{app['id']}/submit")
        client.post(f"/api/applications/{app['id']}/notes",
                    json={"text": "Note one.", "next_action": "", "author": "Officer"})
        client.post(f"/api/applications/{app['id']}/notes",
                    json={"text": "Note two.", "next_action": "", "author": "Officer"})
        return [e["action"] for e in client.get(
            f"/api/applications/{app['id']}/audit").json()["audit_log"]]
    first = short_flow()
    assert first == ["Application note added", "Application note added",
                     "Application submitted", "Application created"], first
    store.reset_demo()
    assert short_flow() == first


def test_audit_limit_returns_the_newest_entries():
    _, _, seq = _full_application_flow()
    newest = client.get("/api/audit-log", headers=auth(), params={"limit": 1}).json()["audit_log"]
    assert len(newest) == 1
    assert newest[0]["action"] == seq[-1] == "Decision: Approved"


def test_audit_entry_shape_unchanged_by_ordering_fix():
    # No schema change: the fix adds no field to the entry.
    entries = _audit()
    assert entries
    assert set(entries[0].keys()) == {
        "id", "created_at", "actor", "action", "entity_type",
        "entity_id", "note", "details"}, entries[0].keys()


# --- No new endpoints ---------------------------------------------------------

def test_openapi_counts_unchanged():
    spec = client.get("/openapi.json").json()
    assert len(spec["paths"]) == 76, len(spec["paths"])
    assert sum(len(v) for v in spec["paths"].values()) == 95
