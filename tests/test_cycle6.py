"""Cycle 6 tests: saved-scenario grace (in-memory demo DB).

Before Cycle 6, ``SizerScenarioCreate`` had no grace field, so the
stored scenarios SC-01/SC-02 were no-grace by definition while the
live sizer (``POST /api/sizer/calculate``) was grace-aware — a saved
scenario could not express a grace period, and ``compare`` always
re-ran the saved side no-grace. Cycle 6 adds optional ``grace_years``
to the create/stored schemas, seeds SC-01/SC-02 explicitly as
grace 0 (their stored payments are unchanged), and makes create +
compare use the stored grace. It also pins the /health readiness
check (demo DB status rides along) and the OpenAPI counts.
"""

import json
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


def _live_sizer(principal, years, grace_years=0):
    return client.post("/api/sizer/calculate", json={
        "principal": principal, "annual_rate_pct": 12, "years": years,
        "grace_years": grace_years}).json()


def _scenarios():
    r = client.get("/api/sizer/scenarios")
    assert r.status_code == 200
    return {s["id"]: s for s in r.json()["scenarios"]}


# --- Seeded scenarios: no-grace by definition, payments unchanged --------

def test_seeded_scenarios_are_no_grace_by_definition():
    scenarios = _scenarios()
    # Explicit grace_years=0 in the seed (Cycle 6); the stored monthly
    # payments are the no-grace figures and must not move.
    assert scenarios["SC-01"]["grace_years"] == 0
    assert scenarios["SC-02"]["grace_years"] == 0
    assert scenarios["SC-01"]["monthly_payment"] == 10801.51
    assert scenarios["SC-02"]["monthly_payment"] == 12912.39
    for sc_id, years, expected in [("SC-01", 15, 10801.51),
                                   ("SC-02", 10, 12912.39)]:
        live = _live_sizer(900000, years, grace_years=0)
        assert live["monthly_payment"] == expected, sc_id
        assert scenarios[sc_id]["monthly_payment"] == live["monthly_payment"]


# --- Creating a scenario with grace ----------------------------------------

def test_create_scenario_with_grace_stores_it():
    r = client.post("/api/sizer/scenarios", json={
        "label": "Abebe — 2y grace", "amount": 1200000, "down_payment": 300000,
        "rate": 12, "years": 15, "extra": 0, "grace_years": 2})
    assert r.status_code == 201, r.text
    sc = r.json()["scenario"]
    assert sc["grace_years"] == 2
    # Financed 900,000 @ 12% over 15y with 2 grace years: post-grace
    # payment over the remaining 13 years, 24 interest-only months.
    live = _live_sizer(900000, 15, grace_years=2)
    assert live["grace_months"] == 24
    assert live["grace_interest_only"] == 9000.0
    assert sc["monthly_payment"] == live["monthly_payment"]
    assert sc["monthly_payment"] > 10801.51  # grace shortens amortisation
    # It reads back with the grace intact.
    again = client.get(f"/api/sizer/scenarios/{sc['id']}").json()["scenario"]
    assert again["grace_years"] == 2
    assert again["monthly_payment"] == sc["monthly_payment"]


def test_create_scenario_without_grace_defaults_to_zero():
    r = client.post("/api/sizer/scenarios", json={
        "label": "No grace", "amount": 1200000, "down_payment": 300000,
        "rate": 12, "years": 15})
    assert r.status_code == 201, r.text
    sc = r.json()["scenario"]
    assert sc["grace_years"] == 0
    assert sc["monthly_payment"] == 10801.51


def test_create_scenario_rejects_bad_grace():
    base = {"label": "Bad grace", "amount": 1200000, "down_payment": 300000,
            "rate": 12, "years": 15}
    assert client.post("/api/sizer/scenarios",
                       json={**base, "grace_years": -1}).status_code == 422
    assert client.post("/api/sizer/scenarios",
                       json={**base, "grace_years": 31}).status_code == 422


# --- Compare uses the saved grace ------------------------------------------

def test_compare_uses_saved_grace():
    r = client.post("/api/sizer/scenarios", json={
        "label": "Abebe — 2y grace", "amount": 1200000, "down_payment": 300000,
        "rate": 12, "years": 15, "extra": 0, "grace_years": 2})
    sc_id = r.json()["scenario"]["id"]
    r = client.post(f"/api/sizer/scenarios/{sc_id}/compare", json={
        "principal": 900000, "annual_rate_pct": 12, "years": 15})
    assert r.status_code == 200, r.text
    body = r.json()
    # Saved side re-runs WITH its 2 grace years (before Cycle 6 it
    # always ran no-grace, so it compared as 10,801.51).
    live_grace = _live_sizer(900000, 15, grace_years=2)
    assert body["saved"]["grace_months"] == 24
    assert body["saved"]["monthly_payment"] == live_grace["monthly_payment"]
    assert body["saved"]["monthly_payment"] > 10801.51
    # Other side is the no-grace comparison the caller asked for.
    assert body["other"]["grace_months"] == 0
    assert body["other"]["monthly_payment"] == 10801.51
    assert body["monthly_difference"] == round(
        10801.51 - live_grace["monthly_payment"], 2)


def test_compare_seeded_no_grace_scenario_unchanged():
    # SC-01 is grace 0, so compare still reproduces its stored figure.
    r = client.post("/api/sizer/scenarios/SC-01/compare", json={
        "principal": 900000, "annual_rate_pct": 12, "years": 10})
    assert r.status_code == 200, r.text
    assert r.json()["saved"]["monthly_payment"] == 10801.51
    assert r.json()["saved"]["grace_months"] == 0


# --- Backwards compatibility: rows saved before Cycle 6 --------------------

def test_legacy_scenario_row_without_grace_reads_as_zero():
    # A row written before Cycle 6 carries no grace_years key at all.
    legacy = {"id": "SC-LEGACY", "label": "Pre-Cycle-6", "amount": 600000,
              "down_payment": 100000, "rate": 12, "years": 10, "extra": 0,
              "monthly_payment": 7156.77}
    with store._LOCK, store._connect() as conn:
        conn.execute("INSERT INTO scenarios (id, data) VALUES (?, ?)",
                     ("SC-LEGACY", json.dumps(legacy)))
        conn.commit()
    r = client.get("/api/sizer/scenarios/SC-LEGACY")
    assert r.status_code == 200, r.text
    assert r.json()["scenario"]["grace_years"] == 0
    # Compare works on the legacy row too (no-grace by definition):
    # the saved side is re-computed from its terms, grace 0.
    r = client.post("/api/sizer/scenarios/SC-LEGACY/compare", json={
        "principal": 500000, "annual_rate_pct": 12, "years": 10})
    assert r.status_code == 200, r.text
    assert r.json()["saved"]["grace_months"] == 0
    assert r.json()["saved"]["monthly_payment"] == _live_sizer(
        500000, 10)["monthly_payment"]


# --- Health / readiness ------------------------------------------------------

def test_health_reports_demo_db_status():
    r = client.get("/health")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok"
    assert body["service"] == "zulu-fund-api"
    db = body["db"]
    assert db["status"] == "ok"
    assert db["mode"] == "memory"  # tests run with ZULU_FUND_DB=:memory:
    assert db["applications"] == 6  # seeded demo applications


def test_health_db_status_is_live_not_hardcoded():
    # The DB check really round-trips: deleting an application moves
    # the reported count.
    assert client.delete("/api/applications/ZT-1006").status_code == 200
    assert client.get("/health").json()["db"]["applications"] == 5


# --- OpenAPI counts: no new routes in Cycle 6 -------------------------------

def test_openapi_counts_unchanged():
    spec = client.get("/openapi.json").json()
    assert len(spec["paths"]) == 76
    assert sum(len(v) for v in spec["paths"].values()) == 95
