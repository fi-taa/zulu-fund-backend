"""Cycle 2 tests: frontend/backend demo-data sync (research fixes),
USD rate 162, PATCH appraisal link, and sizer seed scenarios vs live maths
(in-memory demo DB)."""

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


def _get_app(app_id):
    r = client.get(f"/api/applications/{app_id}")
    assert r.status_code == 200, r.text
    return r.json()["application"]


# --- Seed sync: application amounts / terms / notes -----------------------

def test_seed_hanna_amounts():
    app = _get_app("ZT-1002")
    assert app["requested_amount"] == 880000
    assert app["down_payment"] == 220000
    assert app["property_value"] == 1100000


def test_seed_dawit_amounts_and_equity_note():
    app = _get_app("ZT-1003")
    assert app["requested_amount"] == 720000
    assert app["down_payment"] == 180000
    assert app["property_value"] == 900000
    assert len(app["notes"]) == 1
    note = app["notes"][0]
    assert note["id"] == "n-1003-1"
    assert "ETB 7.5 million" in note["text"]
    assert "minimum equity capital" in note["text"]
    assert "SME / lease" in note["text"] or "SME/lease" in note["text"]


def test_seed_yonas_lease_terms_and_note():
    app = _get_app("ZT-1005")
    assert app["requested_amount"] == 490000
    assert app["down_payment"] == 90000
    assert app["property_value"] == 580000
    assert app["term_years"] == 7
    assert app["annual_rate_pct"] == 13
    assert len(app["notes"]) == 1
    note = app["notes"][0]
    assert note["id"] == "n-1005-1"
    assert "15.5%" in note["text"]
    assert "15% lease minimum" in note["text"]


# --- Seed sync: LN-2004 watch reasons + AL-03 -----------------------------

def test_seed_ln2004_watch_reasons_production_delay():
    r = client.get("/api/loans/LN-2004")
    assert r.status_code == 200
    reasons = r.json()["loan"]["watch_reasons"]
    assert "Production delayed — machinery delivered, first orders not yet delivered" in reasons
    assert not any("Appraisal value below loan balance" in x for x in reasons)


def test_seed_alert_al03_production_delay():
    r = client.get("/api/alerts")
    assert r.status_code == 200
    al03 = next(a for a in r.json()["alerts"] if a["id"] == "AL-03")
    assert al03["message"].startswith("Production delayed on LN-2004")
    assert "Appraisal value below loan balance" not in al03["message"]


# --- Seed sync: reports ----------------------------------------------------

def test_seed_reports():
    r = client.get("/api/reports")
    assert r.status_code == 200
    reports = {rep["id"]: rep for rep in r.json()["reports"]}
    nov = reports["RPT-NOV"]
    assert nov["total_applications"] == 4 and nov["approved"] == 1
    assert nov["missed_payments"] == 1
    oct_ = reports["RPT-OCT"]
    assert oct_["total_applications"] == 0 and oct_["approved"] == 0
    # Financed principals (Cycle 4): Oct = LN-2002 ETB 900,000.
    assert oct_["total_disbursed"] == 900000
    q4 = reports["RPT-Q4"]
    assert q4["total_applications"] == 6 and q4["approved"] == 1
    assert q4["total_disbursed"] == 3400000


# --- FX rate ---------------------------------------------------------------

def test_settings_usd_rate_162():
    r = client.get("/api/settings")
    assert r.status_code == 200
    assert r.json()["settings"]["usd_rate"] == 162


# --- PATCH appraisal link --------------------------------------------------

def _create_app_with_appraisal():
    """Fresh application + appraisal for it. POST /api/appraisals auto-links,
    so the PATCH tests first unlink, then re-link."""
    r = client.post("/api/applications", json={
        "applicant_name": "Cycle Tester", "phone": "+251 900 000 001",
        "email": "cycle.demo@example.et", "monthly_income": 100000,
        "requested_amount": 600000, "down_payment": 100000,
        "property_value": 800000, "property_type": "Manufacturing — test plant",
        "location": "Bole, Addis Ababa", "term_years": 10, "annual_rate_pct": 12})
    assert r.status_code == 201, r.text
    app = r.json()["application"]
    r = client.post("/api/appraisals", json={
        "application_id": app["id"], "property_type": "Plant", "location": "Bole",
        "size_sqm": 80, "condition": "Good", "comparables": [],
        "estimated_value": 800000, "basis": "Comparable sales",
        "valuation_date": "2026-12-03", "confidence": "High", "status": "In progress"})
    assert r.status_code == 201, r.text
    return app["id"], r.json()["appraisal"]["id"]


def test_patch_appraisal_link_and_unlink():
    app_id, apr_id = _create_app_with_appraisal()
    assert _get_app(app_id)["appraisal_id"] == apr_id
    # Unlink with an explicit null.
    r = client.patch(f"/api/applications/{app_id}", json={"appraisal_id": None})
    assert r.status_code == 200, r.text
    assert r.json()["application"]["appraisal_id"] is None
    # Re-link the same appraisal.
    r = client.patch(f"/api/applications/{app_id}", json={"appraisal_id": apr_id})
    assert r.status_code == 200, r.text
    assert r.json()["application"]["appraisal_id"] == apr_id
    # Link survives a fresh read (durable, not local-only).
    assert _get_app(app_id)["appraisal_id"] == apr_id


def test_patch_appraisal_unknown_and_mismatched_rejected():
    app_id, _apr_id = _create_app_with_appraisal()
    r = client.patch(f"/api/applications/{app_id}", json={"appraisal_id": "APR-NOPE"})
    assert r.status_code == 422
    # APR-01 belongs to ZT-1001, not to this application.
    r = client.patch(f"/api/applications/{app_id}", json={"appraisal_id": "APR-01"})
    assert r.status_code == 422
    # Empty id is rejected too.
    r = client.patch(f"/api/applications/{app_id}", json={"appraisal_id": "  "})
    assert r.status_code == 422
    # No partial write: the link is unchanged after the rejected patches.
    assert _get_app(app_id)["appraisal_id"] is not None


def test_patch_appraisal_link_unknown_application_404():
    r = client.patch("/api/applications/NOPE", json={"appraisal_id": "APR-01"})
    assert r.status_code == 404


def test_patch_appraisal_link_blocked_on_decided_application():
    # ZT-1006 is decided; PATCH (any field) stays 409.
    r = client.patch("/api/applications/ZT-1006", json={"appraisal_id": "APR-01"})
    assert r.status_code == 409


def test_patch_safe_fields_still_work_and_omitted_link_untouched():
    r = client.patch("/api/applications/ZT-1002", json={"monthly_income": 65000})
    assert r.status_code == 200, r.text
    app = r.json()["application"]
    assert app["monthly_income"] == 65000
    # Omitting appraisal_id must not clear the existing APR-02 link.
    assert app["appraisal_id"] == "APR-02"


# --- Sizer seed scenarios vs live maths ------------------------------------

def test_sizer_seed_scenarios_match_live_maths():
    r = client.get("/api/sizer/scenarios")
    assert r.status_code == 200
    scenarios = {s["id"]: s for s in r.json()["scenarios"]}
    assert scenarios["SC-01"]["monthly_payment"] == 10801.51
    assert scenarios["SC-02"]["monthly_payment"] == 12912.39
    for sc_id, principal, years, expected in [
            ("SC-01", 900000, 15, 10801.51), ("SC-02", 900000, 10, 12912.39)]:
        live = client.post("/api/sizer/calculate", json={
            "principal": principal, "annual_rate_pct": 12, "years": years}).json()
        assert live["monthly_payment"] == expected, sc_id
        assert scenarios[sc_id]["monthly_payment"] == live["monthly_payment"]
