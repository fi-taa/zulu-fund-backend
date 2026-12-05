"""Password login + providers catalogue (in-memory demo DB)."""

import os

os.environ["ZULU_FUND_DB"] = ":memory:"

import pytest
from fastapi.testclient import TestClient

from main import app
from zulufund import store
from zulufund.security import DEMO_PASSWORD

client = TestClient(app)


@pytest.fixture(autouse=True)
def _fresh_demo_db():
    store.reset_demo()
    yield


def test_providers_lists_password_and_disabled_oidc():
    r = client.get("/api/auth/providers")
    assert r.status_code == 200
    body = r.json()
    assert body["default"] == "password"
    ids = {p["id"]: p for p in body["providers"]}
    assert ids["password"]["enabled"] is True
    assert ids["oidc"]["enabled"] is False


def test_login_ok_and_me():
    r = client.post("/api/auth/login", json={
        "email": "officer.demo@zulufund.et", "password": DEMO_PASSWORD,
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["provider"] == "password"
    assert body["user"]["role"] == "Officer"
    assert "password_hash" not in body["user"]
    token = body["token"]
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["email"] == "officer.demo@zulufund.et"


def test_login_rejects_bad_password():
    r = client.post("/api/auth/login", json={
        "email": "officer.demo@zulufund.et", "password": "wrong",
    })
    assert r.status_code == 401


def test_me_requires_token():
    assert client.get("/api/auth/me").status_code == 401


def test_register_borrower_then_login():
    r = client.post("/api/auth/register", json={
        "name": "Hanna Tesfaye",
        "email": "hanna@example.et",
        "password": "correct-horse",
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["user"]["role"] == "Borrower"
    assert body["user"]["email"] == "hanna@example.et"
    assert "password_hash" not in body["user"]
    again = client.post("/api/auth/login", json={
        "email": "hanna@example.et", "password": "correct-horse",
    })
    assert again.status_code == 200
    dup = client.post("/api/auth/register", json={
        "name": "Hanna Tesfaye",
        "email": "hanna@example.et",
        "password": "correct-horse",
    })
    assert dup.status_code == 409
