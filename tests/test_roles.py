"""Role gates: decisions, role changes, borrower scoping."""

import os

os.environ["ZULU_FUND_DB"] = ":memory:"

import pytest
from fastapi.testclient import TestClient

from main import app
from tests.evidence import verify_all
from zulufund import store
from zulufund.security import DEMO_PASSWORD

client = TestClient(app)


@pytest.fixture(autouse=True)
def _fresh_demo_db():
    store.reset_demo()
    yield


def _login(email: str) -> dict:
    r = client.post("/api/auth/login", json={"email": email, "password": DEMO_PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_borrower_cannot_decide():
    headers = _login("borrower.demo@zulufund.et")
    r = client.post(
        "/api/applications/ZT-1001/decision",
        headers=headers,
        json={"outcome": "Approved", "note": "Nope", "decided_by": "Borrower"},
    )
    assert r.status_code == 403


def test_officer_can_decide_when_ready():
    verify_all(client, "ZT-1001")
    headers = _login("officer.demo@zulufund.et")
    r = client.post(
        "/api/applications/ZT-1001/decision",
        headers=headers,
        json={"outcome": "Approved", "note": "Approved after checks", "decided_by": "Officer"},
    )
    assert r.status_code == 201, r.text


def test_borrower_list_is_scoped():
    headers = _login("borrower.demo@zulufund.et")
    r = client.get("/api/applications", headers=headers)
    assert r.status_code == 200
    apps = r.json()["applications"]
    assert len(apps) >= 1
    assert all(a["applicant_name"] == "Abebe Tesfaye" for a in apps)


def test_borrower_cannot_change_roles():
    headers = _login("borrower.demo@zulufund.et")
    r = client.patch(
        "/api/users/USR-01/role",
        headers=headers,
        json={"role": "Appraiser"},
    )
    assert r.status_code == 403


def test_appraiser_cannot_mark_payment():
    headers = _login("appraiser.demo@zulufund.et")
    r = client.post(
        "/api/loans/LN-2001/payments",
        headers=headers,
        json={"payment_id": "LN-2001-P2", "status": "Paid"},
    )
    assert r.status_code == 403


def test_require_auth_blocks_anonymous(monkeypatch):
    monkeypatch.setenv("ZULU_FUND_REQUIRE_AUTH", "1")
    # auth_required() reads env at call time
    r = client.get("/api/applications")
    assert r.status_code == 401
    monkeypatch.setenv("ZULU_FUND_REQUIRE_AUTH", "0")


def test_require_auth_allows_cors_preflight(monkeypatch):
    monkeypatch.setenv("ZULU_FUND_REQUIRE_AUTH", "1")
    r = client.options(
        "/api/applications",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )
    # Must not be 401 — preflight has no Bearer; CORS middleware answers 200.
    assert r.status_code == 200
    assert r.headers.get("access-control-allow-origin") == "http://localhost:3000"
    monkeypatch.setenv("ZULU_FUND_REQUIRE_AUTH", "0")
