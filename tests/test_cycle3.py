"""Cycle 3 tests: frontend/backend demo-data agreement sweep, the
grace-aware loan schedule endpoint, and grace-aware sizer maths
(in-memory demo DB). Expected values are the frontend's src/lib/data.ts
figures (post-grace amortising payments, start-day due dates)."""

import os

os.environ["ZULU_FUND_DB"] = ":memory:"

import pytest
from fastapi.testclient import TestClient

from main import app
from tests.evidence import verify_all
from zulufund import store

client = TestClient(app)


@pytest.fixture(autouse=True)
def _fresh_demo_db():
    store.reset_demo()
    yield


# --- Seed agreement: loans -------------------------------------------------

# Frontend post-grace monthly payments (amortisingPayment in
# src/lib/loan-math.ts) on the FINANCED principals (Cycle 4):
# LN-2001 1,100,000 -> 13,546 / LN-2002 900,000 -> 11,083 /
# LN-2003 1,400,000 -> 14,664 / LN-2004 900,000 -> 12,310.
EXPECTED_PAYMENTS = {
    "LN-2001": (1100000, 13546, "Manufacturing", 1),
    "LN-2002": (900000, 11083, "Agro-processing", 1),
    "LN-2003": (1400000, 14664, "Agro-processing", 1),
    "LN-2004": (900000, 12310, "Manufacturing", 1),
}


def test_seed_loans_match_frontend_amounts_sector_grace():
    loans = {l["id"]: l for l in client.get("/api/loans").json()["loans"]}
    assert len(loans) == 4
    for loan_id, (principal, monthly, sector, grace) in EXPECTED_PAYMENTS.items():
        loan = loans[loan_id]
        assert loan["principal"] == principal
        assert loan["monthly_payment"] == pytest.approx(monthly, abs=0.5)
        assert loan["sector"] == sector
        assert loan["grace_years"] == grace
        assert len(loan["payments"]) == 6
    # All four loans have a 1-year grace period, so all six seeded rows
    # are interest-only months (whole ETB, like the frontend's Math.round):
    # LN-2001 11,000 / LN-2002 9,000 / LN-2003 12,833 / LN-2004 9,000 —
    # never the post-grace amount. monthly_payment stays post-grace.
    expected_interest_only = {
        "LN-2001": 11000, "LN-2002": 9000, "LN-2003": 12833, "LN-2004": 9000,
    }
    for loan_id, amount in expected_interest_only.items():
        rows = loans[loan_id]["payments"]
        assert all(p["amount"] == amount for p in rows), loan_id
        assert all(p["interest_only"] for p in rows), loan_id


def test_seed_payments_helper_spans_grace_boundary():
    # Direct check of the seed helper: 14 rows on a 1-year-grace loan —
    # the first 12 are interest-only, rows 13+ carry the post-grace amount.
    from zulufund.seed import _payments
    rows = _payments("LN-T", 1200000, 12, 15, "2026-10-01", ["Due"] * 14, 1)
    assert len(rows) == 14
    assert all(p.amount == 12000 and p.interest_only for p in rows[:12])
    assert all(p.amount == 14777 and not p.interest_only for p in rows[12:])
    assert rows[0].due_date == "2026-10-01"
    assert rows[12].due_date == "2027-10-01"
    # No grace: every row is the post-grace amount, none flagged.
    rows = _payments("LN-T", 1200000, 12, 15, "2026-10-01", ["Due"] * 3, 0)
    assert all(p.amount == 14402 and not p.interest_only for p in rows)


def test_seed_loan_due_dates_keep_start_day():
    loans = {l["id"]: l for l in client.get("/api/loans").json()["loans"]}
    # LN-2001 starts on the 25th: dues fall on the 25th, not the 1st.
    dues = [p["due_date"] for p in loans["LN-2001"]["payments"]]
    assert dues == ["2026-11-25", "2026-12-25", "2027-01-25",
                    "2027-02-25", "2027-03-25", "2027-04-25"]
    assert loans["LN-2001"]["payments"][0]["paid_date"] == "2026-11-25"
    # 1st-of-month starts are unchanged.
    assert [p["due_date"] for p in loans["LN-2002"]["payments"][:3]] == [
        "2026-10-01", "2026-11-01", "2026-12-01"]
    assert [p["due_date"] for p in loans["LN-2003"]["payments"][:3]] == [
        "2026-09-01", "2026-10-01", "2026-11-01"]
    assert [p["due_date"] for p in loans["LN-2004"]["payments"][:3]] == [
        "2026-08-01", "2026-09-01", "2026-10-01"]


def test_seed_loan_payment_statuses_match_frontend():
    loans = {l["id"]: l for l in client.get("/api/loans").json()["loans"]}
    assert [p["status"] for p in loans["LN-2001"]["payments"]] == [
        "Paid", "Due", "Upcoming", "Upcoming", "Upcoming", "Upcoming"]
    assert [p["status"] for p in loans["LN-2002"]["payments"]] == [
        "Paid", "Missed", "Due", "Upcoming", "Upcoming", "Upcoming"]
    assert [p["status"] for p in loans["LN-2003"]["payments"]] == [
        "Paid", "Paid", "Paid", "Due", "Upcoming", "Upcoming"]
    assert [p["status"] for p in loans["LN-2004"]["payments"]] == [
        "Paid", "Missed", "Missed", "Due", "Upcoming", "Upcoming"]


# --- Seed agreement: applications, notes, products -------------------------

EXPECTED_MILESTONES = {
    "ZT-1001": ["Site prepared", "Machinery installed", "Production started"],
    "ZT-1002": ["Workshop fitted", "Machinery installed", "First orders delivered"],
    "ZT-1003": ["Land prepared", "Irrigation installed", "First harvest"],
    "ZT-1004": ["Plant built", "Machinery commissioned", "Production started"],
    "ZT-1005": ["Equipment delivered", "Bakery opened"],
    "ZT-1006": ["Workshop built", "Machinery installed", "Production started"],
}


def test_seed_application_milestones_match_frontend():
    apps = {a["id"]: a for a in client.get("/api/applications").json()["applications"]}
    assert len(apps) == 6
    for app_id, milestones in EXPECTED_MILESTONES.items():
        assert apps[app_id]["milestones"] == milestones


def test_seed_yonas_note_has_no_stale_rate_band():
    app = client.get("/api/applications/ZT-1005").json()["application"]
    note = app["notes"][0]["text"]
    assert "7–13%" not in note and "7-13%" not in note
    assert "Rates set by DBE policy and confirmed with DBE at immersion" in note
    assert "15.5%" in note and "15% lease minimum" in note


EXPECTED_PRODUCT_DESCRIPTIONS = {
    "PRD-PROJECT": "Long-term finance for fixed assets — land, civil works, plant and machinery — in DBE priority sectors. Disbursed in stages against project milestones, with a grace period during construction.",
    "PRD-WORKING": "Short-term revolving finance for day-to-day operations of DBE-financed projects — raw materials, wages and running costs.",
    "PRD-SME": "Medium-term finance for small and medium enterprises, including lease financing for equipment. Reduced collateral where a guarantee backs the loan.",
    "PRD-LEASE": "DBE procures equipment on the project's behalf; the project pays lease fees and takes ownership at the end of the term.",
    "PRD-IDEA": "Finance for innovative Ethiopian startups holding an intellectual-property certificate, where the idea itself is part of the security.",
}


def test_seed_product_descriptions_match_frontend():
    products = {p["id"]: p for p in client.get("/api/products").json()["products"]}
    assert len(products) == 5
    for pid, description in EXPECTED_PRODUCT_DESCRIPTIONS.items():
        assert products[pid]["description"] == description


# --- Disbursement stage ------------------------------------------------------

def test_seed_disbursement_stages():
    loans = {l["id"]: l for l in client.get("/api/loans").json()["loans"]}
    # LN-2001 reflects its milestone rows: 1 disbursed, 1 verified,
    # 1 pending; ETB 600,000 of the ETB 1,100,000 financed principal.
    assert loans["LN-2001"]["disbursement_stage"] == (
        "Tranche 1 of 3 disbursed (1 verified, 1 pending) — "
        "ETB 600,000 of ETB 1,100,000")
    # LN-2002/2003/2004 have no milestone rows: their stage is the
    # descriptive frontend label, not milestone-derived — null would
    # disagree with the frontend, so the label is seeded instead.
    assert loans["LN-2002"]["disbursement_stage"] == "Stage 2 of 3 — machinery delivered"
    assert loans["LN-2003"]["disbursement_stage"] == "Stage 3 of 3 — fully disbursed, in production"
    assert loans["LN-2004"]["disbursement_stage"] == "Stage 2 of 3 — machinery delivered, production delayed"


def test_ln2002_ln2003_have_no_milestone_rows():
    for loan_id in ("LN-2002", "LN-2003", "LN-2004"):
        listing = client.get(f"/api/loans/{loan_id}/milestones").json()
        assert listing["count"] == 0
        assert listing["total_planned_etb"] == 0


def test_refresh_stage_keeps_label_for_milestone_free_loan():
    # The milestone-less seed labels must survive a stage refresh.
    store._refresh_disbursement_stage("LN-2002")
    loan = client.get("/api/loans/LN-2002").json()["loan"]
    assert loan["disbursement_stage"] == "Stage 2 of 3 — machinery delivered"


def test_milestone_flow_stage_names_verified_and_pending():
    r = client.post("/api/applications", json={
        "applicant_name": "Stage Tester", "phone": "", "email": "",
        "monthly_income": 100000, "requested_amount": 600000, "down_payment": 0,
        "property_value": 800000, "property_type": "Plant", "location": "Bole",
        "term_years": 10, "annual_rate_pct": 12})
    app_id = r.json()["application"]["id"]
    r = client.post("/api/appraisals", json={
        "application_id": app_id, "property_type": "Plant", "location": "Bole",
        "size_sqm": 80, "condition": "Good", "comparables": [],
        "estimated_value": 800000, "basis": "Comparable sales",
        "valuation_date": "2026-12-03", "confidence": "High", "status": "Done"})
    assert r.status_code == 201, r.text
    verify_all(client, app_id)
    r = client.post(f"/api/applications/{app_id}/decision",
                    json={"outcome": "Approved", "note": "All checks passed",
                          "decided_by": "Officer"})
    assert r.status_code == 201, r.text
    loan = client.post("/api/loans", json={"application_id": app_id}).json()["loan"]
    loan_id = loan["id"]
    assert loan["disbursement_stage"] is None
    m1 = client.post(f"/api/loans/{loan_id}/milestones",
                     json={"title": "Tranche one", "amount_etb": 400000}).json()["milestone"]
    m2 = client.post(f"/api/loans/{loan_id}/milestones",
                     json={"title": "Tranche two", "amount_etb": 200000}).json()["milestone"]
    client.post(f"/api/milestones/{m1['id']}/verify",
                json={"verified_by": "Officer"})
    client.post(f"/api/milestones/{m1['id']}/disburse", json={"actor": "Officer"})
    stage = client.get(f"/api/loans/{loan_id}").json()["loan"]["disbursement_stage"]
    assert stage == ("Tranche 1 of 2 disbursed (0 verified, 1 pending) — "
                     "ETB 400,000 of ETB 600,000")


# --- Grace-aware schedule endpoint ------------------------------------------

def test_loan_schedule_ln2001_grace_aware():
    r = client.get("/api/loans/LN-2001/schedule")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["loan_id"] == "LN-2001"
    assert data["grace_years"] == 1 and data["grace_months"] == 12
    assert data["monthly_payment"] == pytest.approx(13546, abs=0.5)
    assert data["grace_interest_only"] == pytest.approx(11000, abs=0.01)
    rows = data["schedule"]
    assert len(rows) == 180
    # Grace months 1-12: interest-only ETB 11,000, balance never moves.
    for row in rows[:12]:
        assert row["interest_only"] is True
        assert row["payment"] == pytest.approx(11000, abs=0.01)
        assert row["principal"] == 0
        assert row["interest"] == pytest.approx(11000, abs=0.01)
        assert row["balance"] == pytest.approx(1100000, abs=0.01)
    assert rows[0]["due_date"] == "2026-11-25"
    assert rows[11]["due_date"] == "2027-10-25"
    # Month 13: first amortising payment, principal starts to fall.
    assert rows[12]["interest_only"] is False
    assert rows[12]["payment"] == pytest.approx(13546, abs=0.5)
    assert rows[12]["principal"] > 0
    assert rows[12]["due_date"] == "2027-11-25"
    # The loan fully repays; totals are the sum of the rows.
    assert rows[-1]["balance"] == pytest.approx(0, abs=0.01)
    assert rows[-1]["due_date"] == "2041-10-25"
    assert data["totals"]["months"] == 180
    assert data["totals"]["total_paid"] == pytest.approx(
        sum(row["payment"] for row in rows), abs=0.01)
    assert data["totals"]["total_interest"] == pytest.approx(
        sum(row["interest"] for row in rows), abs=0.01)
    assert data["totals"]["total_interest"] == pytest.approx(
        data["totals"]["total_paid"] - 1100000, abs=1)
    # Stored simplified rows are still present alongside the schedule.
    assert len(data["payments"]) == 6
    assert data["disbursement_stage"].startswith("Tranche 1 of 3 disbursed")


def test_loan_schedule_ln2004_and_unknown_loan():
    data = client.get("/api/loans/LN-2004/schedule").json()
    assert data["grace_months"] == 12
    assert data["grace_interest_only"] == pytest.approx(9000, abs=0.01)
    assert all(row["payment"] == pytest.approx(9000, abs=0.01)
               for row in data["schedule"][:12])
    assert data["schedule"][12]["payment"] == pytest.approx(12310, abs=0.5)
    assert len(data["schedule"]) == 144
    assert client.get("/api/loans/LN-9999/schedule").status_code == 404


def test_loan_schedule_zero_grace_loan():
    r = client.post("/api/applications", json={
        "applicant_name": "No Grace", "phone": "", "email": "",
        "monthly_income": 100000, "requested_amount": 600000, "down_payment": 0,
        "property_value": 800000, "property_type": "Plant", "location": "Bole",
        "term_years": 10, "annual_rate_pct": 12, "grace_years": 0})
    app_id = r.json()["application"]["id"]
    client.post("/api/appraisals", json={
        "application_id": app_id, "property_type": "Plant", "location": "Bole",
        "size_sqm": 80, "condition": "Good", "comparables": [],
        "estimated_value": 800000, "basis": "Comparable sales",
        "valuation_date": "2026-12-03", "confidence": "High", "status": "Done"})
    verify_all(client, app_id)
    client.post(f"/api/applications/{app_id}/decision",
                json={"outcome": "Approved", "note": "All checks passed",
                      "decided_by": "Officer"})
    loan = client.post("/api/loans",
                       json={"application_id": app_id, "start_date": "2026-12-01"}).json()["loan"]
    data = client.get(f"/api/loans/{loan['id']}/schedule").json()
    assert data["grace_months"] == 0
    assert data["grace_interest_only"] == 0
    assert len(data["schedule"]) == 120
    assert not any(row["interest_only"] for row in data["schedule"])
    assert data["schedule"][0]["payment"] == pytest.approx(
        data["monthly_payment"], abs=0.5)
    assert data["schedule"][-1]["balance"] == pytest.approx(0, abs=0.01)


def test_schedule_totals_agree_with_sizer():
    sched = client.get("/api/loans/LN-2001/schedule").json()
    sizer = client.post("/api/sizer/calculate", json={
        "principal": 1100000, "annual_rate_pct": 12, "years": 15,
        "grace_years": 1}).json()
    assert sizer["monthly_payment"] == pytest.approx(
        sched["monthly_payment"], abs=0.5)
    # Cycle 4: both endpoints run the same simulation (_amortisation_rows),
    # so the totals agree to the cent — the old abs=100 tolerance hid a
    # few-cents drift between the sizer's closed form and the row sums.
    assert sizer["total_cost"] == pytest.approx(
        sched["totals"]["total_paid"], abs=0.01)
    assert sizer["total_interest"] == pytest.approx(
        sched["totals"]["total_interest"], abs=0.01)


# --- Grace-aware sizer ---------------------------------------------------------

def test_sizer_calculate_with_grace():
    r = client.post("/api/sizer/calculate", json={
        "principal": 1500000, "annual_rate_pct": 12, "years": 15, "grace_years": 1})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["monthly_payment"] == pytest.approx(18471, abs=0.5)
    assert data["grace_months"] == 12
    assert data["grace_interest_only"] == pytest.approx(15000, abs=0.01)
    assert data["months"] == 180
    # 12 interest-only months + 168 post-grace payments - principal.
    # The closed form (grace interest + rounded monthly x 168) agrees with
    # the row-summed total to the cent for this loan.
    assert data["total_cost"] == pytest.approx(
        15000 * 12 + data["monthly_payment"] * 168, abs=1)
    # total_interest is the sum of the rounded row interest, not
    # total_cost - principal: per-row rounding leaves up to ~ETB 0.50
    # between the two, so the tolerance here is 1, not 0.01.
    assert data["total_interest"] == pytest.approx(
        data["total_cost"] - 1500000, abs=1)


def test_sizer_calculate_no_grace_unchanged():
    r = client.post("/api/sizer/calculate", json={
        "principal": 1000000, "annual_rate_pct": 12, "years": 10})
    data = r.json()
    assert data["monthly_payment"] == pytest.approx(14347.09, abs=0.01)
    assert data["months"] == 120
    assert data["grace_months"] == 0
    assert data["grace_interest_only"] == 0


def test_sizer_calculate_grace_plus_extra():
    base = client.post("/api/sizer/calculate", json={
        "principal": 1000000, "annual_rate_pct": 12, "years": 10,
        "grace_years": 1}).json()
    extra = client.post("/api/sizer/calculate", json={
        "principal": 1000000, "annual_rate_pct": 12, "years": 10,
        "extra_monthly_payment": 5000, "grace_years": 1}).json()
    assert extra["months"] < base["months"]
    assert extra["total_interest"] < base["total_interest"]
    assert extra["grace_months"] == 12
