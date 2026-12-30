"""Cycle 12 tests: product-linked LTV caps.

Applications now carry an optional ``product_id`` link (Cycle 10's
design note: decision warnings used the fund-wide LTV cap because
applications carried no product link). The link is set at create or
via PATCH, validated against the products table (422 if unknown),
and cleared by an explicit null. Decided applications still 409.

* Warnings use the linked product's ``max_ltv_pct`` as the cap when a
  product is linked, otherwise the fund settings cap (80%) as before.
  The warning sentence wording is unchanged — only the cap number
  changes. A linked product that has since been deactivated still
  supplies its cap: the link was made while it was active.
* Seed links (sector name + term fit; PRD-WORKING is short-term
  working capital and PRD-IDEA is inactive innovation, so neither
  matches): ZT-1001, ZT-1002, ZT-1004, ZT-1006 -> PRD-PROJECT;
  ZT-1005 -> PRD-LEASE; ZT-1003 stays unlinked (sector name points
  to PRD-PROJECT but PRD-SME is a live alternative and the note
  flags the SME/lease channel as unconfirmed).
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
        "applicant_name": "Cycle 12 Tester", "phone": "+251 911 000 012",
        "email": "cycle12.demo@example.et", "monthly_income": 60000,
        "requested_amount": 1000000, "down_payment": 100000,
        "property_value": 1250000, "property_type": "Agro-processing plant",
        "location": "Bole, Addis Ababa", "term_years": 10,
        "annual_rate_pct": 12, "sector": "Agro-processing",
        "project_name": "Cycle 12 test", "grace_years": 0,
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


def _get_app(app_id):
    r = client.get(f"/api/applications/{app_id}")
    assert r.status_code == 200, r.text
    return r.json()["application"]


# --- Create with product_id -------------------------------------------------

def test_create_with_valid_product_id_stores_it():
    app = _create_application(product_id="PRD-WORKING")
    assert app["product_id"] == "PRD-WORKING"
    assert _get_app(app["id"])["product_id"] == "PRD-WORKING"


def test_create_without_product_id_stays_unlinked():
    app = _create_application()
    assert app["product_id"] is None


def test_create_with_unknown_product_id_is_422():
    r = client.post("/api/applications", json={
        "applicant_name": "Cycle 12 Tester", "monthly_income": 60000,
        "requested_amount": 1000000, "down_payment": 100000,
        "property_value": 1250000, "term_years": 10,
        "annual_rate_pct": 12, "product_id": "PRD-NOPE"})
    assert r.status_code == 422, r.text
    assert "PRD-NOPE" in r.json()["detail"]


# --- PATCH product_id --------------------------------------------------------

def test_patch_links_unlinks_and_rejects_unknown():
    app = _create_application()
    assert app["product_id"] is None

    r = client.patch(f"/api/applications/{app['id']}",
                     json={"product_id": "PRD-WORKING"})
    assert r.status_code == 200, r.text
    assert r.json()["application"]["product_id"] == "PRD-WORKING"

    # Explicit null unlinks; an omitted field would leave it alone.
    r = client.patch(f"/api/applications/{app['id']}",
                     json={"product_id": None})
    assert r.status_code == 200, r.text
    assert r.json()["application"]["product_id"] is None

    r = client.patch(f"/api/applications/{app['id']}",
                     json={"product_id": "PRD-NOPE"})
    assert r.status_code == 422, r.text
    assert "PRD-NOPE" in r.json()["detail"]
    # The failed PATCH left the link alone.
    assert _get_app(app["id"])["product_id"] is None

    # PATCHing another field does not touch the link.
    r = client.patch(f"/api/applications/{app['id']}",
                     json={"product_id": "PRD-LEASE"})
    assert r.status_code == 200, r.text
    r = client.patch(f"/api/applications/{app['id']}",
                     json={"monthly_income": 70000})
    assert r.status_code == 200, r.text
    assert r.json()["application"]["product_id"] == "PRD-LEASE"


def test_patch_product_id_on_decided_application_is_409():
    # ZT-1006 is seeded Decided (Approved).
    r = client.patch("/api/applications/ZT-1006",
                     json={"product_id": "PRD-WORKING"})
    assert r.status_code == 409, r.text
    assert _get_app("ZT-1006")["product_id"] == "PRD-PROJECT"


# --- Seed links --------------------------------------------------------------

def test_seed_product_links():
    assert _get_app("ZT-1001")["product_id"] == "PRD-PROJECT"
    assert _get_app("ZT-1002")["product_id"] == "PRD-PROJECT"
    assert _get_app("ZT-1004")["product_id"] == "PRD-PROJECT"
    assert _get_app("ZT-1006")["product_id"] == "PRD-PROJECT"
    assert _get_app("ZT-1005")["product_id"] == "PRD-LEASE"
    # ZT-1003 stays unlinked: sector name points to PRD-PROJECT but
    # PRD-SME is a live alternative and the channel is unconfirmed.
    assert _get_app("ZT-1003")["product_id"] is None


# --- Warnings use the linked product's cap -----------------------------------

def test_warnings_use_linked_product_cap():
    # PRD-WORKING caps LTV at 70%. Financed 900,000 / appraised
    # 1,200,000 = 75%: inside the 80% fund cap, over the 70% product
    # cap. The value check passes (1,200,000 >= 1,000,000), so only
    # the LTV warning fires — with 70%, not 80%.
    app = _create_application(product_id="PRD-WORKING",
                              requested_amount=1000000, down_payment=100000)
    _add_appraisal(app["id"], 1200000, status="Done")
    assert _warnings(app["id"]) == [
        "Loan-to-value against the appraised value is 75.0%, above the product cap of 70%"]


def test_warnings_fall_back_to_fund_cap_when_unlinked():
    # Same figures, no product link: 75% is inside the fund cap of
    # 80%, so no warning at all.
    app = _create_application(requested_amount=1000000, down_payment=100000)
    _add_appraisal(app["id"], 1200000, status="Done")
    assert _warnings(app["id"]) == []


def test_warnings_use_product_cap_even_when_product_inactive():
    # PRD-IDEA is inactive but its 70% cap still applies to an
    # application linked to it: the link was made while it was active.
    app = _create_application(product_id="PRD-IDEA",
                              requested_amount=1000000, down_payment=100000)
    _add_appraisal(app["id"], 1200000, status="Done")
    assert _warnings(app["id"]) == [
        "Loan-to-value against the appraised value is 75.0%, above the product cap of 70%"]


def test_warnings_use_product_cap_for_both_warning_kinds():
    # Linked to PRD-WORKING (70%): appraisal below the requested
    # amount AND LTV above the product cap. Wording is identical to
    # the fund-cap warnings — only the cap number changes.
    app = _create_application(product_id="PRD-WORKING",
                              requested_amount=1000000, down_payment=250000)
    _add_appraisal(app["id"], 800000, status="Done")
    assert _warnings(app["id"]) == [
        "Appraised value (ETB 800,000) is below the requested amount (ETB 1,000,000)",
        "Loan-to-value against the appraised value is 93.8%, above the product cap of 70%"]


def test_unlinking_restores_fund_cap():
    # Linked: 75% LTV warns against the 70% product cap. Unlinked:
    # the same 75% is inside the 80% fund cap and the warning clears.
    app = _create_application(product_id="PRD-WORKING",
                              requested_amount=1000000, down_payment=100000)
    _add_appraisal(app["id"], 1200000, status="Done")
    assert _warnings(app["id"]) == [
        "Loan-to-value against the appraised value is 75.0%, above the product cap of 70%"]
    r = client.patch(f"/api/applications/{app['id']}",
                     json={"product_id": None})
    assert r.status_code == 200, r.text
    assert _warnings(app["id"]) == []


# --- No new endpoints ---------------------------------------------------------

def test_openapi_counts_unchanged():
    spec = client.get("/openapi.json").json()
    assert len(spec["paths"]) == 76
    assert sum(len(v) for v in spec["paths"].values()) == 95
