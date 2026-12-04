"""Cycle 11 tests: follow-ups list honours its query filters.

Cycle 10 left ``GET /api/follow-ups`` ignoring the ``loan_id`` query
the frontend sends (``src/lib/api.ts`` filters client-side instead).
The server now filters on ``loan_id`` and ``application_id`` (both
ANDed); with neither query the full list is returned, as before.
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


def _followups(**params):
    r = client.get("/api/follow-ups", params=params)
    assert r.status_code == 200, r.text
    return r.json()["follow_ups"]


def test_filter_by_loan_returns_only_that_loans_followups():
    # Seeded: FU-01 belongs to LN-2004, FU-02 to LN-2002, FU-03 to
    # application ZT-1002 — none of the others may leak through.
    got = _followups(loan_id="LN-2004")
    assert [f["id"] for f in got] == ["FU-01"]
    got = _followups(loan_id="LN-2002")
    assert [f["id"] for f in got] == ["FU-02"]


def test_filter_by_loan_with_none_returns_empty():
    # LN-2001 has notes but no follow-ups at all.
    assert _followups(loan_id="LN-2001") == []
    # An unknown loan id is also empty, not an error.
    assert _followups(loan_id="LN-9999") == []


def test_no_filter_returns_all_followups():
    got = _followups()
    assert {f["id"] for f in got} == {"FU-01", "FU-02", "FU-03"}


def test_filter_by_application_returns_only_that_applications_followups():
    got = _followups(application_id="ZT-1002")
    assert [f["id"] for f in got] == ["FU-03"]
    assert _followups(application_id="ZT-1001") == []


def test_filters_combine_and_new_followups_are_visible():
    # A follow-up created for a loan shows up under that loan only.
    r = client.post("/api/follow-ups", json={
        "loan_id": "LN-2001", "text": "Chase the missed instalment.",
        "next_action": "Call the borrower this week."})
    assert r.status_code == 201, r.text
    created = r.json()["follow_up"]
    assert [f["id"] for f in _followups(loan_id="LN-2001")] == [created["id"]]
    assert _followups(loan_id="LN-2004") == [
        f for f in _followups() if f["loan_id"] == "LN-2004"]
    # Both filters together AND: no follow-up has both links.
    assert _followups(loan_id="LN-2004", application_id="ZT-1002") == []
