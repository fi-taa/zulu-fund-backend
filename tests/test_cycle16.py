"""Cycle 16 tests: rules-check body/path product_id validation.

Cycle 9 found the rules-check body carried a ``product_id`` the router
ignored in favour of the path param — a caller could ask about one
product and get the answer for another. Since Cycle 16 the router
returns 422 when the body product_id differs from the path, and the
body field is optional: matching or absent proceeds as before.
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


def _check_body(**overrides):
    # Cycle 25: income 20,000, not 15,000 — the 800,000 / 20-year /
    # 13% payment is ETB 9,372.61, 62.5% of a 15,000 income, so the
    # affordability check added in Cycle 25 would fail the old
    # boundary body. The exact 15,000 income boundary is covered in
    # test_cycle25 with a smaller loan.
    body = {"product_id": "PRD-PROJECT", "loan_amount": 800000,
            "property_value": 1000000, "term_years": 20,
            "monthly_income": 20000, "annual_rate_pct": 13}
    body.update(overrides)
    return body


def test_rules_check_mismatched_body_product_id_is_422():
    r = client.post("/api/products/PRD-PROJECT/rules-check",
                    json=_check_body(product_id="PRD-IDEA"))
    assert r.status_code == 422, r.text
    assert "PRD-IDEA" in r.text and "PRD-PROJECT" in r.text


def test_rules_check_matching_body_product_id_proceeds():
    r = client.post("/api/products/PRD-PROJECT/rules-check",
                    json=_check_body(product_id="PRD-PROJECT"))
    assert r.status_code == 200, r.text
    assert r.json()["product_id"] == "PRD-PROJECT"
    assert r.json()["passed"] is True


def test_rules_check_absent_body_product_id_proceeds():
    body = _check_body()
    del body["product_id"]
    r = client.post("/api/products/PRD-PROJECT/rules-check", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["product_id"] == "PRD-PROJECT"
    assert r.json()["passed"] is True
