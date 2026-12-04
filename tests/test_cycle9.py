"""Cycle 9 tests: decline path, settings validation, rules-check.

Pins the second live end-to-end variant run against uvicorn on :8129
(``ZULU_FUND_DB=:memory:``, Dec 3, 2026, 91/91 checks passed) — the
paths Cycle 8 did NOT cover:

* Decline: approve with no appraisal is 422, Declined records with its
  reason, the application stays Decided, no loan can be booked from it
  (422), a second decision is 409, and terms/documents are frozen after
  the decision (409). The decline shows in history and the audit trail,
  and the dashboard is unchanged by it.
* Settings: PUT /api/settings used to accept max_ltv_pct=150 and
  usd_rate=-5 with 200 (live-E2E finding, fixed in schemas.py with the
  same bounds Cycle 5 added to products/appraisals). Out-of-range
  values are now 422 and leave the stored settings untouched.
* Rules-check: an out-of-range request against PRD-PROJECT fails
  exactly the five out-of-range rules (LTV 100.0, term 25, income
  10,000, rate 15, affordability over six times income) while amount
  and active pass; the boundary values (LTV 80, term 20, rate 13,
  income 20,000 — the 15,000 income boundary moved to test_cycle25
  once Cycle 25 added the affordability check) all pass; the inactive
  PRD-IDEA fails only the active check.
"""

import datetime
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
        "applicant_name": "Cycle 9 Tester", "phone": "+251 911 000 009",
        "email": "cycle9.demo@example.et", "monthly_income": 40000,
        "requested_amount": 600000, "down_payment": 120000,
        "property_value": 750000, "property_type": "SME workshop",
        "location": "Hawassa, Sidama", "term_years": 10,
        "annual_rate_pct": 12, "sector": "Manufacturing",
        "project_name": "Cycle 9 test", "grace_years": 0,
        "collateral": "Workshop lease"}
    body.update(overrides)
    r = client.post("/api/applications", json=body)
    assert r.status_code == 201, r.text
    return r.json()["application"]


def test_decline_path_freezes_application_and_blocks_booking():
    app = _create_application()
    app_id = app["id"]
    assert app_id == "ZT-1007"

    # Approval needs a completed appraisal; declining does not.
    assert client.post(f"/api/applications/{app_id}/decision",
                       json={"outcome": "Approved", "note": "Too early"}
                       ).status_code == 422

    r = client.post(f"/api/applications/{app_id}/decision",
                    json={"outcome": "Declined",
                          "note": "Income ETB 40,000 cannot support ETB 600,000.",
                          "decided_by": "Officer"})
    assert r.status_code == 201, r.text
    decided = r.json()["application"]
    assert decided["status"] == "Decided"
    assert decided["decision"]["outcome"] == "Declined"
    assert "Income ETB 40,000" in decided["decision"]["note"]
    assert decided["decision"]["decided_at"] == datetime.date.today().isoformat()

    # No loan can ever be booked from a Declined application.
    r = client.post("/api/loans", json={"application_id": app_id})
    assert r.status_code == 422, r.text
    assert "Approved" in r.text

    # The decision is final and the terms/documents are frozen with it.
    assert client.post(f"/api/applications/{app_id}/decision",
                       json={"outcome": "Approved", "note": "Second decision"}
                       ).status_code == 409
    assert client.patch(f"/api/applications/{app_id}",
                        json={"requested_amount": 500000}).status_code == 409
    assert client.post(f"/api/applications/{app_id}/documents",
                       json={"document_id": "id"}).status_code == 409

    # History + audit trail record the decline with its reason.
    hist = client.get(f"/api/applications/{app_id}/history").json()["history"]
    assert any("Decision: Declined" in e["action"] for e in hist)
    audit = client.get(f"/api/applications/{app_id}/audit").json()["audit_log"]
    assert any(e["action"] == "Decision: Declined" for e in audit)

    # The dashboard is unchanged: no loan, no extra waiting application.
    stats = client.get("/api/dashboard/stats").json()
    assert stats["total_loans"] == 4
    assert stats["portfolio_etb"] == 4300000
    assert stats["applications_waiting"] == 5


def test_settings_reject_out_of_range_values():
    seed = client.get("/api/settings").json()["settings"]
    assert seed["usd_rate"] == 162
    assert seed["max_ltv_pct"] == 80

    # Each out-of-range field is a 422, and none of them persists.
    for bad in ({"max_ltv_pct": 150}, {"max_ltv_pct": -1},
                {"max_term_years": 0}, {"max_term_years": 31},
                {"min_monthly_income": -100},
                {"max_affordability_pct": 101},
                {"default_rate_pct": 101}, {"usd_rate": -5},
                {"usd_rate": 0}):
        r = client.put("/api/settings", json={**seed, **bad})
        assert r.status_code == 422, (bad, r.text)
    assert client.get("/api/settings").json()["settings"] == seed

    # A valid update still works and persists.
    r = client.put("/api/settings", json={**seed, "usd_rate": 165})
    assert r.status_code == 200, r.text
    assert client.get("/api/settings").json()["settings"]["usd_rate"] == 165


def test_rules_check_out_of_range_boundary_and_inactive():
    body = {"product_id": "PRD-PROJECT", "loan_amount": 5000000,
            "property_value": 5000000, "term_years": 25,
            "monthly_income": 10000, "annual_rate_pct": 15}
    r = client.post("/api/products/PRD-PROJECT/rules-check", json=body)
    assert r.status_code == 200, r.text
    rc = r.json()
    assert rc["passed"] is False
    by_rule = {c["rule"]: c for c in rc["checks"]}
    assert len(rc["checks"]) == 7  # Cycle 25: + affordability check
    # LTV = 5,000,000 / 5,000,000 x 100 = 100.0
    assert by_rule["LTV <= 80.0%"] == {"rule": "LTV <= 80.0%", "value": 100.0,
                                       "passed": False}
    assert by_rule["Term <= 20 years"]["passed"] is False
    assert by_rule["Monthly income >= ETB 15,000"]["passed"] is False
    assert by_rule["Amount <= ETB 50,000,000"]["passed"] is True
    assert by_rule["Rate within 7.0–13.0%"]["passed"] is False
    # Cycle 25: the 5,000,000 / 25-year / 15% payment is over six
    # times the 10,000 income, far above the 50% affordability cap.
    afford = by_rule["Monthly payment <= 50.0% of income"]
    assert afford["passed"] is False and afford["value"] > 50
    assert by_rule["Product is active"]["passed"] is True
    assert sum(1 for c in rc["checks"] if not c["passed"]) == 5

    # Boundary values (exactly at each cap) all pass. Cycle 25: the
    # income is 20,000, not 15,000 — the 800,000 / 20-year / 13%
    # payment is ETB 9,372.61, 62.5% of a 15,000 income, so the old
    # boundary body fails the affordability check added in Cycle 25.
    # The exact 15,000 income boundary is covered in test_cycle25.
    r = client.post("/api/products/PRD-PROJECT/rules-check", json={
        "product_id": "PRD-PROJECT", "loan_amount": 800000,
        "property_value": 1000000, "term_years": 20,
        "monthly_income": 20000, "annual_rate_pct": 13})
    assert r.json()["passed"] is True, r.text

    # The inactive product fails only the active check. Cycle 25:
    # income 25,000, not 20,000 — the 500,000 / 5-year / 10% payment
    # is ETB 10,624, 53.1% of a 20,000 income, so the old body fails
    # the affordability check too.
    r = client.post("/api/products/PRD-IDEA/rules-check", json={
        "product_id": "PRD-IDEA", "loan_amount": 500000,
        "property_value": 1000000, "term_years": 5,
        "monthly_income": 25000, "annual_rate_pct": 10})
    rc = r.json()
    assert rc["passed"] is False
    failed = [c for c in rc["checks"] if not c["passed"]]
    assert len(failed) == 1 and failed[0]["rule"] == "Product is active"

    assert client.post("/api/products/PRD-NOPE/rules-check", json={
        "product_id": "PRD-NOPE", "loan_amount": 1000,
        "property_value": 2000, "term_years": 1,
        "monthly_income": 20000, "annual_rate_pct": 10}).status_code == 404
