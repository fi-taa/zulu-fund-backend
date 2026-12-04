"""Cycle 25 tests: product-rules consistency — rules-check vs warnings.

Two genuine inconsistencies, found by the Cycle 25 live audit
(uvicorn :8155, ``ZULU_FUND_DB=:memory:``, Dec 4, 2026, 94/94
checks passed pre-fix with the two bugs demonstrated live):

1. LTV basis mismatch. The rules-check computed LTV on the GROSS
   loan amount while the decision warnings, the sizer and loan
   booking all use the FINANCED principal (requested minus down
   payment). Same economics, opposite answers: 1,000,000 against a
   1,200,000 value failed rules-check at 83.3% while the warnings
   path passed it at 75%. Fix: ``RulesCheckRequest`` takes an
   optional ``down_payment`` (default 0, so old callers are
   unchanged) and the check uses ``max(0, loan - down)``.
2. Affordability enforced nowhere. ``FundSettings`` carries
   ``max_affordability_pct`` (seed 50%) but no code path read it:
   the Cycle 9 boundary case (800,000 / 20 years / 13% on ETB 15,000
   income) passed all six rules-check checks while the sizer payment
   was ETB 9,372.61 — 62.5% of income — and no warning fired on the
   matching application either. Fix: both paths now price the same
   monthly payment the sizer returns for the terms (post-grace, on
   the financed principal) and compare it with the income against
   the settings cap. ``RulesCheckRequest`` also takes an optional
   ``grace_years`` (default 0) so a grace case can be priced
   exactly; the warnings path uses the application's own grace.

Deliberate, NOT changed (pinned here, verified live):
* The fund ``max_ltv_pct`` is the FALLBACK cap, not a ceiling over
  products: lowering it moves the warnings of unlinked applications
  but does not change any product's rules-check — the linked
  product's own cap governs (PRD-LEASE is seeded at 85%, above the
  80% fund cap, so a ceiling would silently neuter a real product).
  What DOES flow a settings change into rules-check is the
  affordability cap, which lives only in settings.
* The affordability warning, like the other warnings, only fires on
  a Done appraisal, and it warns rather than blocks: an
  unaffordable application still approves and books.
* An inactive product still fails only the active check in
  rules-check, and a linked inactive product still supplies its cap
  in warnings (Cycle 12).

Consequences for older tests (updated, not weakened):
* test_cycle9's boundary body now uses income 20,000 (the old
  15,000 body fails the new affordability check at 62.5%); the
  exact 15,000 income boundary is covered here instead.
* test_cycle16's rules-check body likewise uses income 20,000.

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


def _rules(product="PRD-PROJECT", **over):
    body = {"loan_amount": 800000, "property_value": 1000000,
            "term_years": 20, "monthly_income": 20000,
            "annual_rate_pct": 13}
    body.update(over)
    r = client.post(f"/api/products/{product}/rules-check", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def _by_rule(rc):
    return {c["rule"]: c for c in rc["checks"]}


def _create_application(**over):
    body = {"applicant_name": "Cycle 25 Tester", "phone": "+251 911 000 025",
            "email": "cycle25.demo@example.et", "monthly_income": 60000,
            "requested_amount": 1000000, "down_payment": 100000,
            "property_value": 1250000, "property_type": "Agro-processing plant",
            "location": "Bole, Addis Ababa", "term_years": 10,
            "annual_rate_pct": 12, "sector": "Agro-processing",
            "project_name": "Cycle 25 test", "grace_years": 0,
            "collateral": "Plant lease"}
    body.update(over)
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
    apr = r.json()["appraisal"]
    r = client.patch(f"/api/applications/{app_id}",
                     json={"appraisal_id": apr["id"]})
    assert r.status_code == 200, r.text
    return apr


def _warnings(app_id):
    r = client.get(f"/api/applications/{app_id}")
    assert r.status_code == 200, r.text
    return r.json()["application"]["warnings"]


def _set_settings(**over):
    seed = client.get("/api/settings").json()["settings"]
    r = client.put("/api/settings", json={**seed, **over})
    assert r.status_code == 200, r.text
    return r.json()["settings"]


# --- 1. LTV on the financed principal ----------------------------------------

def test_rules_check_ltv_uses_financed_principal():
    # The live Cycle 25 case: 1,000,000 against 1,200,000 with a
    # 100,000 down payment. Gross it is 83.3% (fail); financed it is
    # 900,000 / 1,200,000 = 75.0% (pass) — the answer the warnings
    # path always gave.
    rc = _rules(loan_amount=1000000, property_value=1200000, term_years=10,
                monthly_income=60000, annual_rate_pct=12,
                down_payment=100000)
    assert _by_rule(rc)["LTV <= 80.0%"] == {"rule": "LTV <= 80.0%",
                                            "value": 75.0, "passed": True}
    assert rc["passed"] is True
    # Same case, no down payment: gross == financed, still fails.
    rc = _rules(loan_amount=1000000, property_value=1200000, term_years=10,
                monthly_income=60000, annual_rate_pct=12)
    assert _by_rule(rc)["LTV <= 80.0%"] == {"rule": "LTV <= 80.0%",
                                            "value": 83.3, "passed": False}
    assert rc["passed"] is False


def test_rules_check_and_warnings_agree_on_the_same_case():
    # The two paths now answer the same question the same way.
    rc = _rules(loan_amount=1000000, property_value=1200000, term_years=10,
                monthly_income=60000, annual_rate_pct=12,
                down_payment=100000)
    assert _by_rule(rc)["LTV <= 80.0%"]["passed"] is True
    assert _by_rule(rc)["Monthly payment <= 50.0% of income"]["passed"] is True
    app = _create_application(requested_amount=1000000, down_payment=100000)
    _add_appraisal(app["id"], 1200000)
    assert _warnings(app["id"]) == []


def test_rules_check_ltv_boundary_on_financed_basis():
    # Financed exactly at the 80% cap passes; 1,000 ETB over fails.
    rc = _rules(loan_amount=1000000, property_value=1000000, term_years=10,
                monthly_income=60000, annual_rate_pct=12,
                down_payment=200000)
    assert _by_rule(rc)["LTV <= 80.0%"] == {"rule": "LTV <= 80.0%",
                                            "value": 80.0, "passed": True}
    rc = _rules(loan_amount=1000000, property_value=1000000, term_years=10,
                monthly_income=60000, annual_rate_pct=12,
                down_payment=199000)
    assert _by_rule(rc)["LTV <= 80.0%"] == {"rule": "LTV <= 80.0%",
                                            "value": 80.1, "passed": False}


def test_rules_check_down_payment_above_amount_finances_nothing():
    # Same floor as the sizer and loan booking: a down payment above
    # the amount finances nothing, it does not finance a negative
    # principal.
    rc = _rules(loan_amount=500000, property_value=1000000, term_years=10,
                monthly_income=60000, annual_rate_pct=12,
                down_payment=600000)
    assert _by_rule(rc)["LTV <= 80.0%"] == {"rule": "LTV <= 80.0%",
                                            "value": 0.0, "passed": True}
    assert _by_rule(rc)["Monthly payment <= 50.0% of income"] == {
        "rule": "Monthly payment <= 50.0% of income", "value": 0.0,
        "passed": True}


def test_rules_check_rejects_negative_down_payment_and_grace():
    base = {"loan_amount": 800000, "property_value": 1000000,
            "term_years": 20, "monthly_income": 20000,
            "annual_rate_pct": 13}
    for bad in ({"down_payment": -1}, {"grace_years": -1},
                {"grace_years": 31}):
        r = client.post("/api/products/PRD-PROJECT/rules-check",
                        json={**base, **bad})
        assert r.status_code == 422, (bad, r.text)


# --- 2. Affordability in rules-check ------------------------------------------

def test_rules_check_affordability_boundary():
    # 800,000 / 20 years / 13% prices at ETB 9,372.61 a month.
    # Income 18,746 -> 49.998% (displays 50.0, passes); income
    # 18,700 -> 50.1% (fails). The verdict uses the unrounded
    # figure, like the LTV check.
    rc = _rules(monthly_income=18746)
    assert _by_rule(rc)["Monthly payment <= 50.0% of income"] == {
        "rule": "Monthly payment <= 50.0% of income", "value": 50.0,
        "passed": True}
    assert rc["passed"] is True
    rc = _rules(monthly_income=18700)
    assert _by_rule(rc)["Monthly payment <= 50.0% of income"] == {
        "rule": "Monthly payment <= 50.0% of income", "value": 50.1,
        "passed": False}
    assert rc["passed"] is False


def test_rules_check_affordability_uses_financed_principal():
    # 1,000,000 / 10 years / 12% is ETB 14,347.09 a month — 57.4%
    # of a 25,000 income (fail). A 200,000 down payment finances
    # 800,000 instead: ETB 11,477.68 — 45.9% (pass).
    rc = _rules(loan_amount=1000000, property_value=1250000, term_years=10,
                monthly_income=25000, annual_rate_pct=12)
    assert _by_rule(rc)["Monthly payment <= 50.0% of income"] == {
        "rule": "Monthly payment <= 50.0% of income", "value": 57.4,
        "passed": False}
    rc = _rules(loan_amount=1000000, property_value=1250000, term_years=10,
                monthly_income=25000, annual_rate_pct=12,
                down_payment=200000)
    assert _by_rule(rc)["Monthly payment <= 50.0% of income"] == {
        "rule": "Monthly payment <= 50.0% of income", "value": 45.9,
        "passed": True}


def test_rules_check_grace_raises_the_payment():
    # 900,000 / 10 years / 12% on a 30,000 income: no grace the
    # payment is ETB 12,912.39 (43.0%, pass); five grace years make
    # the post-grace payment ETB 20,020.00 (66.7%, fail).
    rc = _rules(loan_amount=900000, property_value=1500000, term_years=10,
                monthly_income=30000, annual_rate_pct=12, grace_years=0)
    assert _by_rule(rc)["Monthly payment <= 50.0% of income"] == {
        "rule": "Monthly payment <= 50.0% of income", "value": 43.0,
        "passed": True}
    rc = _rules(loan_amount=900000, property_value=1500000, term_years=10,
                monthly_income=30000, annual_rate_pct=12, grace_years=5)
    assert _by_rule(rc)["Monthly payment <= 50.0% of income"] == {
        "rule": "Monthly payment <= 50.0% of income", "value": 66.7,
        "passed": False}


def test_rules_check_zero_income_affordability_fails_with_no_value():
    rc = _rules(monthly_income=0)
    afford = _by_rule(rc)["Monthly payment <= 50.0% of income"]
    assert afford == {"rule": "Monthly payment <= 50.0% of income",
                      "value": None, "passed": False}
    assert _by_rule(rc)["Monthly income >= ETB 15,000"]["passed"] is False
    assert rc["passed"] is False


def test_rules_check_income_boundary_at_exact_minimum():
    # The exact 15,000 income boundary, lost from the Cycle 9
    # boundary body once affordability was added: a small loan keeps
    # the payment (ETB 1,171.58, 7.8% of income) well inside the cap
    # while LTV sits exactly at 80%.
    rc = _rules(loan_amount=100000, property_value=125000, term_years=20,
                monthly_income=15000, annual_rate_pct=13)
    assert rc["passed"] is True, rc
    assert _by_rule(rc)["Monthly income >= ETB 15,000"]["passed"] is True
    assert _by_rule(rc)["LTV <= 80.0%"]["value"] == 80.0


def test_rules_check_affordability_follows_settings_cap():
    # The Cycle 9 boundary case at 46.9% passes at the seed cap of
    # 50%; lowering the cap to 40% flips it, restoring 50% flips it
    # back. A settings change now reaches rules-check.
    assert _by_rule(_rules())["Monthly payment <= 50.0% of income"]["passed"] is True
    _set_settings(max_affordability_pct=40)
    rc = _rules()
    assert _by_rule(rc)["Monthly payment <= 40.0% of income"] == {
        "rule": "Monthly payment <= 40.0% of income", "value": 46.9,
        "passed": False}
    assert rc["passed"] is False
    _set_settings(max_affordability_pct=50)
    assert _by_rule(_rules())["Monthly payment <= 50.0% of income"]["passed"] is True


def test_rules_check_has_seven_checks():
    rc = _rules()
    assert len(rc["checks"]) == 7
    assert [c["rule"] for c in rc["checks"]] == [
        "LTV <= 80.0%", "Term <= 20 years", "Monthly income >= ETB 15,000",
        "Amount <= ETB 50,000,000", "Rate within 7.0–13.0%",
        "Monthly payment <= 50.0% of income", "Product is active"]


# --- 3. Affordability in the warnings path -------------------------------------

def test_warnings_affordability_fires_on_done_appraisal():
    # The live Cycle 25 case: 800,000 / 20 years / 13% on ETB 15,000
    # income is ETB 9,372.61 a month, 62.5% of income. LTV is exactly
    # 80% and the value covers the request, so affordability is the
    # only warning.
    app = _create_application(requested_amount=800000, down_payment=0,
                              monthly_income=15000, term_years=20,
                              annual_rate_pct=13)
    _add_appraisal(app["id"], 1000000)
    assert _warnings(app["id"]) == [
        "Monthly payment (ETB 9,372.61) is 62.5% of monthly income "
        "(ETB 15,000), above the 50% affordability cap"]


def test_warnings_affordability_boundary():
    app = _create_application(requested_amount=800000, down_payment=0,
                              monthly_income=18746, term_years=20,
                              annual_rate_pct=13)
    _add_appraisal(app["id"], 1000000)
    assert _warnings(app["id"]) == []
    app2 = _create_application(requested_amount=800000, down_payment=0,
                               monthly_income=18700, term_years=20,
                               annual_rate_pct=13)
    _add_appraisal(app2["id"], 1000000)
    assert _warnings(app2["id"]) == [
        "Monthly payment (ETB 9,372.61) is 50.1% of monthly income "
        "(ETB 18,700), above the 50% affordability cap"]


def test_warnings_affordability_follows_settings_cap():
    app = _create_application(requested_amount=800000, down_payment=0,
                              monthly_income=20000, term_years=20,
                              annual_rate_pct=13)
    _add_appraisal(app["id"], 1000000)
    assert _warnings(app["id"]) == []  # 46.9% inside the 50% cap
    _set_settings(max_affordability_pct=40)
    assert _warnings(app["id"]) == [
        "Monthly payment (ETB 9,372.61) is 46.9% of monthly income "
        "(ETB 20,000), above the 40% affordability cap"]
    _set_settings(max_affordability_pct=50)
    assert _warnings(app["id"]) == []


def test_warnings_affordability_needs_done_appraisal():
    # Like the other warnings: nothing fires without a Done appraisal.
    app = _create_application(requested_amount=800000, down_payment=0,
                              monthly_income=15000, term_years=20,
                              annual_rate_pct=13)
    assert _warnings(app["id"]) == []
    _add_appraisal(app["id"], 1000000, status="In progress")
    assert _warnings(app["id"]) == []


def test_warnings_affordability_uses_grace():
    # Same terms, same income: no grace the payment is affordable,
    # five grace years make the post-grace payment unaffordable.
    base = {"requested_amount": 900000, "down_payment": 0,
            "monthly_income": 30000, "term_years": 10,
            "annual_rate_pct": 12}
    app = _create_application(grace_years=0, **base)
    _add_appraisal(app["id"], 1500000)
    assert _warnings(app["id"]) == []
    app2 = _create_application(grace_years=5, **base)
    _add_appraisal(app2["id"], 1500000)
    assert _warnings(app2["id"]) == [
        "Monthly payment (ETB 20,020) is 66.7% of monthly income "
        "(ETB 30,000), above the 50% affordability cap"]


def test_warnings_affordability_zero_income():
    app = _create_application(requested_amount=800000, down_payment=0,
                              monthly_income=0, term_years=20,
                              annual_rate_pct=13)
    _add_appraisal(app["id"], 1000000)
    assert _warnings(app["id"]) == [
        "Monthly payment (ETB 9,372.61) cannot be covered by a monthly "
        "income of ETB 0"]


def test_warnings_affordability_does_not_block_decision_or_booking():
    # WARN, not block: the unaffordable application still approves
    # and books, with the warning riding on the decision response.
    app = _create_application(requested_amount=800000, down_payment=0,
                              monthly_income=15000, term_years=20,
                              annual_rate_pct=13)
    _add_appraisal(app["id"], 1000000)
    for doc in ["id", "income", "bank", "title", "photo"]:
        r = client.post(f"/api/applications/{app['id']}/documents",
                        json={"document_id": doc})
        assert r.status_code == 200, r.text
    r = client.post(f"/api/applications/{app['id']}/decision",
                    json={"outcome": "Approved",
                          "note": "Approved with affordability noted.",
                          "decided_by": "Officer"})
    assert r.status_code == 201, r.text
    assert r.json()["application"]["warnings"] == [
        "Monthly payment (ETB 9,372.61) is 62.5% of monthly income "
        "(ETB 15,000), above the 50% affordability cap"]
    r = client.post("/api/loans", json={"application_id": app["id"]})
    assert r.status_code == 201, r.text
    assert r.json()["loan"]["principal"] == 800000


# --- 4. Settings flow, inactive product, counts -------------------------------

def test_fund_ltv_cap_does_not_override_product_cap_in_rules_check():
    # Deliberate (Cycle 12): the linked product's own cap governs
    # rules-check. Lowering the fund cap to 70% leaves a 75% LTV
    # against PRD-PROJECT (cap 80%) passing — while the same 75%
    # on an UNLINKED application starts warning (fund cap fallback).
    rc = _rules(loan_amount=750000, property_value=1000000, term_years=10,
                monthly_income=60000, annual_rate_pct=12)
    assert _by_rule(rc)["LTV <= 80.0%"]["passed"] is True
    _set_settings(max_ltv_pct=70)
    rc = _rules(loan_amount=750000, property_value=1000000, term_years=10,
                monthly_income=60000, annual_rate_pct=12)
    assert _by_rule(rc)["LTV <= 80.0%"]["passed"] is True
    app = _create_application(requested_amount=1000000, down_payment=100000)
    _add_appraisal(app["id"], 1200000)
    assert _warnings(app["id"]) == [
        "Loan-to-value against the appraised value is 75.0%, above the product cap of 70%"]
    _set_settings(max_ltv_pct=80)
    assert _warnings(app["id"]) == []


def test_inactive_product_rules_check_now_has_seven_checks():
    rc = _rules("PRD-IDEA", loan_amount=500000, property_value=1000000,
                term_years=5, monthly_income=25000, annual_rate_pct=10)
    assert len(rc["checks"]) == 7
    failed = [c for c in rc["checks"] if not c["passed"]]
    assert len(failed) == 1 and failed[0]["rule"] == "Product is active"
    assert rc["passed"] is False


def test_openapi_counts_unchanged():
    spec = client.get("/openapi.json").json()
    assert len(spec["paths"]) == 73
    assert sum(len(v) for v in spec["paths"].values()) == 91
