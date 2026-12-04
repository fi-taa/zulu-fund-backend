"""Cycle 18 tests: follow-ups must name an existing loan or application.

The Cycle 18 live sweep found POST /api/follow-ups returned 201 for a
loan_id that does not exist ("NOPE") — the record was orphaned, never
surfaced on any loan or application. Every other create that names a
parent (appraisal, loan booking, milestone) 404s on an unknown parent;
follow-ups now do the same.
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


def test_followup_unknown_loan_is_404():
    r = client.post("/api/follow-ups",
                    json={"loan_id": "NOPE", "text": "Chase this."})
    assert r.status_code == 404, r.text
    assert "NOPE" in r.text


def test_followup_unknown_application_is_404():
    r = client.post("/api/follow-ups",
                    json={"application_id": "NOPE", "text": "Chase docs."})
    assert r.status_code == 404, r.text
    assert "NOPE" in r.text


def test_followup_one_bad_target_among_two_is_404():
    r = client.post("/api/follow-ups",
                    json={"loan_id": "LN-2001", "application_id": "NOPE",
                          "text": "Chase this."})
    assert r.status_code == 404, r.text


def test_followup_known_loan_still_201():
    r = client.post("/api/follow-ups",
                    json={"loan_id": "LN-2001", "text": "Chase the missed instalment.",
                          "next_action": "Call the borrower this week."})
    assert r.status_code == 201, r.text
    assert r.json()["follow_up"]["loan_id"] == "LN-2001"


def test_followup_known_application_still_201():
    r = client.post("/api/follow-ups",
                    json={"application_id": "ZT-1002", "text": "Chase documents."})
    assert r.status_code == 201, r.text
    assert r.json()["follow_up"]["application_id"] == "ZT-1002"
