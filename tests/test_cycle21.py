"""Cycle 21 tests: live validation-gap sweep fixes.

The Cycle 21 live sweep (uvicorn :8123, ``ZULU_FUND_DB=:memory:``,
166 checks, 161 pass) found five real bugs — all in the same class
as Cycle 18's orphaned follow-ups: an endpoint silently accepting
input it should reject.

1. POST /api/borrowers with an existing id silently OVERWROTE the
   stored borrower (save_borrower upserts), resetting its totals to
   0 and its watchlist to Green. Products and appraisals already 409
   on a duplicate id; borrowers now do the same.
2. PATCH /api/applications accepted any status except "Decided":
   "Ready to decide" with incomplete documents succeeded with 200
   and left the stored status contradicting the documents, although
   the router's own comment says status is derived and never set by
   a direct PATCH. No status may be PATCHed now.
3. POST /api/applications and PATCH accepted down_payment above
   requested_amount — equity above the amount requested, which the
   frontend's own validation rejects ("otherwise there is nothing to
   borrow"). Both now 422 (checked against the MERGED values on
   PATCH, so lowering the request below the stored down payment
   fails too).
4. POST /api/loans booked a zero-principal loan (principal 0.0, 120
   instalments of ETB 0.00) when the down payment covered the whole
   request. Booking now 422s when there is nothing to finance — the
   backstop for any application that reaches booking that way (e.g.
   down == requested, which create still tolerates).
5. POST /api/appraisals/{id}/complete on an already-Done appraisal
   wrote a second "Appraisal completed" audit entry every time.
   A re-complete is now an idempotent no-op: 200, unchanged, no
   audit entry.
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
        "applicant_name": "Cycle 21 Tester", "phone": "+251 911 000 021",
        "email": "cycle21.demo@example.et", "monthly_income": 60000,
        "requested_amount": 500000, "down_payment": 100000,
        "property_value": 700000, "property_type": "Manufacturing plant",
        "location": "Bole, Addis Ababa", "term_years": 10,
        "annual_rate_pct": 12, "sector": "Manufacturing",
        "project_name": "Cycle 21 test", "grace_years": 0,
        "collateral": "Plant lease"}
    body.update(overrides)
    r = client.post("/api/applications", json=body)
    assert r.status_code == 201, r.text
    return r.json()["application"]


def _approve_with_done_appraisal(app_id, value=700000):
    r = client.post("/api/appraisals", json={
        "application_id": app_id, "property_type": "Plant",
        "location": "Bole, Addis Ababa", "size_sqm": 100,
        "condition": "Good", "comparables": [],
        "estimated_value": value, "basis": "Comparable sales",
        "valuation_date": "2026-12-03", "confidence": "High",
        "status": "Done"})
    assert r.status_code == 201, r.text
    appraisal = r.json()["appraisal"]
    r = client.patch(f"/api/applications/{app_id}",
                     json={"appraisal_id": appraisal["id"]})
    assert r.status_code == 200, r.text
    verify_all(client, app_id)
    r = client.post(f"/api/applications/{app_id}/decision",
                    json={"outcome": "Approved", "note": "All checks passed"})
    assert r.status_code == 201, r.text
    return appraisal


# --- 1. Borrower duplicate id ----------------------------------------------

def test_create_borrower_with_existing_id_is_409_and_leaves_original():
    r = client.post("/api/borrowers",
                    json={"id": "BR-01", "name": "Impostor Name"})
    assert r.status_code == 409, r.text
    assert "BR-01" in r.json()["detail"]
    original = client.get("/api/borrowers/BR-01").json()["borrower"]
    assert original["name"] == "Meron Tadesse"
    assert original["total_borrowed"] == 1100000
    assert original["active_loans"] == 1
    assert original["watchlist"] == "Green"


def test_create_borrower_without_id_still_works():
    r = client.post("/api/borrowers", json={"name": "New Borrower"})
    assert r.status_code == 201, r.text
    assert r.json()["borrower"]["id"].startswith("BR-")
    assert r.json()["borrower"]["total_borrowed"] == 0


# --- 2. PATCH may not set status --------------------------------------------

@pytest.mark.parametrize("status", ["Decided", "Ready to decide",
                                   "Missing docs", "New"])
def test_patch_cannot_set_any_status(status):
    # ZT-1003 is undecided with only one document complete: before
    # Cycle 21, "Ready to decide" succeeded with 200 and left the
    # stored status contradicting the documents.
    r = client.patch("/api/applications/ZT-1003", json={"status": status})
    assert r.status_code == 400, r.text
    assert "derived" in r.json()["detail"]
    assert client.get("/api/applications/ZT-1003").json()[
        "application"]["status"] == "New"


def test_patch_without_status_still_works():
    r = client.patch("/api/applications/ZT-1003",
                     json={"monthly_income": 50000})
    assert r.status_code == 200, r.text
    assert r.json()["application"]["monthly_income"] == 50000


# --- 3. Down payment must not exceed the requested amount --------------------

def test_create_with_down_payment_above_requested_is_422():
    r = client.post("/api/applications", json={
        "applicant_name": "Cycle 21 Tester", "monthly_income": 60000,
        "requested_amount": 100000, "down_payment": 150000,
        "property_value": 700000, "term_years": 10,
        "annual_rate_pct": 12})
    assert r.status_code == 422, r.text
    assert "down_payment" in r.json()["detail"]


def test_patch_raising_down_payment_above_requested_is_422():
    app = _create_application(requested_amount=500000, down_payment=100000)
    r = client.patch(f"/api/applications/{app['id']}",
                     json={"down_payment": 600000})
    assert r.status_code == 422, r.text
    assert client.get(f"/api/applications/{app['id']}").json()[
        "application"]["down_payment"] == 100000


def test_patch_lowering_request_below_stored_down_payment_is_422():
    # The check runs on the MERGED values: lowering the request alone
    # can push the stored down payment over it.
    app = _create_application(requested_amount=500000, down_payment=400000)
    r = client.patch(f"/api/applications/{app['id']}",
                     json={"requested_amount": 300000})
    assert r.status_code == 422, r.text
    assert client.get(f"/api/applications/{app['id']}").json()[
        "application"]["requested_amount"] == 500000


def test_patch_down_payment_to_zero_and_nulls_do_not_crash():
    # 0 is a real value (not "unset"), and an explicit null means
    # "leave it alone" — neither may 500 the merged-value check.
    app = _create_application(requested_amount=500000, down_payment=100000)
    r = client.patch(f"/api/applications/{app['id']}",
                     json={"down_payment": 0})
    assert r.status_code == 200, r.text
    assert r.json()["application"]["down_payment"] == 0
    r = client.patch(f"/api/applications/{app['id']}",
                     json={"requested_amount": None, "down_payment": None})
    assert r.status_code == 200, r.text
    assert r.json()["application"]["requested_amount"] == 500000


# --- 4. Booking a zero-principal loan ----------------------------------------

def test_booking_with_down_payment_equal_to_request_is_422():
    # down == requested is tolerated at create (100% equity is a
    # degenerate input, like the sizer's floored zero), but booking
    # it must fail: there is nothing to finance.
    app = _create_application(requested_amount=500000, down_payment=500000)
    _approve_with_done_appraisal(app["id"])
    r = client.post("/api/loans", json={"application_id": app["id"]})
    assert r.status_code == 422, r.text
    assert "Nothing to borrow" in r.json()["detail"]
    assert client.get("/api/loans").json()["loans"] == [
        l for l in client.get("/api/loans").json()["loans"]
        if l["application_id"] != app["id"]]


def test_booking_with_positive_principal_still_works():
    app = _create_application(requested_amount=500000, down_payment=100000)
    _approve_with_done_appraisal(app["id"])
    r = client.post("/api/loans", json={"application_id": app["id"]})
    assert r.status_code == 201, r.text
    assert r.json()["loan"]["principal"] == 400000


# --- 5. Re-completing an appraisal is an idempotent no-op --------------------

def test_complete_appraisal_twice_writes_one_audit_entry():
    r = client.post("/api/appraisals", json={
        "application_id": "ZT-1003", "property_type": "Farm",
        "location": "Adama", "size_sqm": 100, "condition": "Good",
        "comparables": [], "estimated_value": 900000,
        "basis": "Comparable sales", "valuation_date": "2026-12-03",
        "confidence": "High", "status": "In progress"})
    assert r.status_code == 201, r.text
    apr_id = r.json()["appraisal"]["id"]

    def completed_count():
        return client.get("/api/audit-log", params={
            "entity_type": "appraisal", "entity_id": apr_id,
            "action": "Appraisal completed", "limit": 100}
        ).json()["count"]

    assert completed_count() == 0
    r1 = client.post(f"/api/appraisals/{apr_id}/complete")
    assert r1.status_code == 200, r1.text
    assert r1.json()["appraisal"]["status"] == "Done"
    assert completed_count() == 1
    r2 = client.post(f"/api/appraisals/{apr_id}/complete")
    assert r2.status_code == 200, r2.text
    assert r2.json()["appraisal"]["status"] == "Done"
    assert completed_count() == 1


# --- No new endpoints ---------------------------------------------------------

def test_openapi_counts_unchanged():
    spec = client.get("/openapi.json").json()
    assert len(spec["paths"]) == 76
    assert sum(len(v) for v in spec["paths"].values()) == 95
