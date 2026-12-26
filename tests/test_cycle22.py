"""Cycle 22 tests: sizer maths edge-case audit + early-warning scoring audit.

Pinned from the Cycle 22 live sweep (uvicorn :8135,
``ZULU_FUND_DB=:memory:``, Dec 4, 2026, 149/149 checks passed).
No real bug was found — every edge case already behaved correctly —
so these tests pin the correct behaviour instead of fixing anything:

Sizer (all via POST /api/sizer/calculate, plus booking/scenario paths):
* grace == full term and grace > term are capped to n-1 grace months,
  so at least one amortising month remains (5y/5y grace -> 59 grace
  months, monthly ETB 1,212,000; 5y/10y grace is identical).
* zero interest rate: no interest at all, grace months cost nothing.
* 1-year term (the shortest the schema allows) and 1y term + 1y grace
  (capped to 11 grace months).
* huge extra payments (extra >> monthly): early payoff — ETB 1,000,000
  @ 12% / 20y + ETB 100,000/mo pays off in 10 months, ETB 53,311.51
  interest (verified against an independent simulation in the live
  sweep; the first draft of that sweep expected 11 months and was
  wrong, the API was right).
* extra during grace goes straight to principal: ETB 500,000 @ 12% /
  10y, 1y grace, + ETB 50,000/mo pays off inside the grace window in
  10 months (ETB 27,500 interest, ETB 527,500 total).
* 30-year term (the longest allowed) and 30y + 30y grace (359 grace
  months, 1 amortising month).
* negative inputs are 422 (Pydantic bounds); zero principal returns
  the all-zero result with 200.
* down == requested: create still tolerates it (201, the Cycle 21
  contract), booking 422s "Nothing to borrow"; a scenario with
  down == amount finances nothing (monthly 0).
* schedule totals == sizer totals to the cent for a booked grace loan,
  final balance 0.

Early warning (hand recompute, Dec 4, 2026):
* LN-2001 0 Low, LN-2002 50 Medium, LN-2003 15 Low, LN-2004 90 High.
  The seeded scores drift with the calendar (past-due and age points
  depend on today), so the test re-implements the rules from the
  scoring-rules endpoint independently and compares — it does not
  hard-code the scores. The Dec 4 values are pinned in the comment
  above, not in the assertions.
* watchlist transitions Green -> Amber -> Red -> recovery on a fresh
  loan, with risk scores following (0 -> 30 -> 60 -> 0).
* alert acknowledge: 200, persists, idempotent, 404 for unknown.

No new endpoints: OpenAPI stays 71 paths / 89 ops.
"""

import datetime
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


def _sizer(**kw):
    body = {"principal": kw.pop("principal"), "annual_rate_pct": kw.pop("rate"),
            "years": kw.pop("years")}
    body.update(kw)
    r = client.post("/api/sizer/calculate", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def _cents_consistent(s, principal):
    """total_cost - total_interest is the principal within row rounding."""
    tol = s["months"] * 0.02 + 0.05
    assert abs((s["total_cost"] - s["total_interest"]) - principal) <= tol, s
    assert s["months"] > 0 and s["total_cost"] >= 0 and s["total_interest"] >= 0


# --- Sizer: grace == term / grace > term ------------------------------------

def test_grace_equal_to_full_term_caps_at_n_minus_1():
    s = _sizer(principal=1200000, rate=12, years=5, grace_years=5)
    assert s["grace_months"] == 59
    assert s["months"] == 60
    assert s["monthly_payment"] == 1212000.0  # 1 month amortisation
    assert s["total_interest"] == 720000.0    # 59 x 12,000 + 12,000
    assert s["total_cost"] == 1920000.0
    _cents_consistent(s, 1200000)


def test_grace_longer_than_term_is_identical_to_grace_equal_to_term():
    capped = _sizer(principal=1200000, rate=12, years=5, grace_years=5)
    over = _sizer(principal=1200000, rate=12, years=5, grace_years=10)
    assert over["grace_months"] == 59
    assert over == capped


# --- Sizer: zero rate ---------------------------------------------------------

def test_zero_rate_pays_no_interest():
    s = _sizer(principal=600000, rate=0, years=10)
    assert s["monthly_payment"] == 5000.0
    assert s["total_interest"] == 0
    assert s["total_cost"] == 600000.0
    assert s["months"] == 120
    assert s["grace_interest_only"] == 0


def test_zero_rate_with_grace_months_cost_nothing():
    s = _sizer(principal=600000, rate=0, years=10, grace_years=2)
    assert s["grace_months"] == 24
    assert s["total_cost"] == 600000.0
    assert s["months"] == 120


# --- Sizer: shortest and longest terms ---------------------------------------

def test_one_year_term_and_one_year_grace():
    s = _sizer(principal=120000, rate=12, years=1)
    assert s["months"] == 12
    assert s["monthly_payment"] == 10661.85
    _cents_consistent(s, 120000)
    g = _sizer(principal=120000, rate=12, years=1, grace_years=1)
    assert g["grace_months"] == 11  # capped: at least one amortising month
    assert g["months"] == 12
    assert g["monthly_payment"] == 121200.0


def test_thirty_year_term_and_thirty_year_grace():
    s = _sizer(principal=1000000, rate=12, years=30)
    assert s["months"] == 360
    assert s["monthly_payment"] == 10286.13
    _cents_consistent(s, 1000000)
    g = _sizer(principal=1000000, rate=12, years=30, grace_years=30)
    assert g["grace_months"] == 359
    assert g["months"] == 360
    assert g["monthly_payment"] == 1010000.0


# --- Sizer: extra payments ----------------------------------------------------

def test_huge_extra_payment_pays_off_early():
    # ETB 100,000/mo extra on a ~ETB 11,011/mo loan: independent
    # simulation (live sweep) also gives 10 months / ETB 53,311.51.
    s = _sizer(principal=1000000, rate=12, years=20,
               extra_monthly_payment=100000)
    assert s["months"] == 10
    assert s["total_interest"] == 53311.51
    assert s["total_cost"] == 1053311.5
    _cents_consistent(s, 1000000)


def test_extra_during_grace_pays_principal_down_inside_grace():
    # 12 x ETB 50,000 of extra covers the ETB 500,000 principal before
    # the grace window ends: payoff in 10 grace months.
    s = _sizer(principal=500000, rate=12, years=10, grace_years=1,
               extra_monthly_payment=50000)
    assert s["months"] == 10
    assert s["total_interest"] == 27500.0
    assert s["total_cost"] == 527500.0
    _cents_consistent(s, 500000)


# --- Sizer: invalid / zero inputs ---------------------------------------------

@pytest.mark.parametrize("body", [
    {"principal": -1, "annual_rate_pct": 12, "years": 10},
    {"principal": 100000, "annual_rate_pct": -5, "years": 10},
    {"principal": 100000, "annual_rate_pct": 12, "years": 0},
    {"principal": 100000, "annual_rate_pct": 12, "years": 31},
    {"principal": 100000, "annual_rate_pct": 12, "years": 10,
     "extra_monthly_payment": -100},
    {"principal": 100000, "annual_rate_pct": 12, "years": 10,
     "grace_years": -1},
    {"principal": 100000, "annual_rate_pct": 12, "years": 10,
     "grace_years": 31},
])
def test_negative_or_out_of_range_sizer_inputs_are_422(body):
    r = client.post("/api/sizer/calculate", json=body)
    assert r.status_code == 422, r.text


def test_zero_principal_returns_all_zero_result():
    s = _sizer(principal=0, rate=12, years=10)
    assert s == {"monthly_payment": 0.0, "total_interest": 0.0,
                 "total_cost": 0.0, "months": 0, "first_month_interest": 0.0,
                 "grace_months": 0, "grace_interest_only": 0.0}


# --- down == requested: create tolerates, booking refuses ---------------------

def _create_application(**overrides):
    body = {
        "applicant_name": "Cycle 22 Tester", "phone": "+251 911 000 022",
        "email": "cycle22.demo@example.et", "monthly_income": 60000,
        "requested_amount": 500000, "down_payment": 100000,
        "property_value": 700000, "property_type": "Manufacturing plant",
        "location": "Bole, Addis Ababa", "term_years": 10,
        "annual_rate_pct": 12, "sector": "Manufacturing",
        "project_name": "Cycle 22 test", "grace_years": 0,
        "collateral": "Plant lease"}
    body.update(overrides)
    r = client.post("/api/applications", json=body)
    assert r.status_code == 201, r.text
    return r.json()["application"]


def _approve(app_id, value=700000):
    r = client.post("/api/appraisals", json={
        "application_id": app_id, "property_type": "Plant",
        "location": "Bole, Addis Ababa", "size_sqm": 100,
        "condition": "Good", "comparables": [],
        "estimated_value": value, "basis": "Comparable sales",
        "valuation_date": "2026-12-03", "confidence": "High",
        "status": "Done"})
    assert r.status_code == 201, r.text
    apr = r.json()["appraisal"]["id"]
    assert client.patch(f"/api/applications/{app_id}",
                        json={"appraisal_id": apr}).status_code == 200
    verify_all(client, app_id)
    r = client.post(f"/api/applications/{app_id}/decision",
                    json={"outcome": "Approved", "note": "All checks passed"})
    assert r.status_code == 201, r.text


def test_down_equal_to_requested_create_201_but_booking_422():
    app = _create_application(requested_amount=500000, down_payment=500000)
    _approve(app["id"])
    r = client.post("/api/loans", json={"application_id": app["id"]})
    assert r.status_code == 422, r.text
    assert "Nothing to borrow" in r.json()["detail"]
    assert all(l["application_id"] != app["id"]
               for l in client.get("/api/loans").json()["loans"])


def test_scenario_with_down_equal_to_amount_finances_nothing():
    r = client.post("/api/sizer/scenarios", json={
        "label": "Cycle 22 zero-financed", "amount": 500000,
        "down_payment": 500000, "rate": 12, "years": 10,
        "extra": 0, "grace_years": 0})
    assert r.status_code == 201, r.text
    assert r.json()["scenario"]["monthly_payment"] == 0


# --- Schedule == sizer to the cent for a booked grace loan --------------------

def test_booked_grace_loan_schedule_matches_sizer_to_the_cent():
    app = _create_application(requested_amount=1200000, down_payment=300000,
                              term_years=10, grace_years=1)
    _approve(app["id"], value=1600000)
    r = client.post("/api/loans", json={"application_id": app["id"]})
    assert r.status_code == 201, r.text
    loan = r.json()["loan"]
    assert loan["principal"] == 900000
    sched = client.get(f"/api/loans/{loan['id']}/schedule").json()
    sizer = _sizer(principal=900000, rate=12, years=10, grace_years=1)
    assert sched["totals"]["total_paid"] == sizer["total_cost"]
    assert sched["totals"]["total_interest"] == sizer["total_interest"]
    assert sched["totals"]["months"] == sizer["months"]
    assert sched["monthly_payment"] == sizer["monthly_payment"]
    assert sched["schedule"][-1]["balance"] == 0
    assert sched["grace_months"] == 12
    assert all(row["interest_only"] for row in sched["schedule"][:12])
    assert not sched["schedule"][12]["interest_only"]


# --- Early warning: independent hand recompute --------------------------------

def _hand_score(loan):
    """Re-implement the scoring rules from /scoring-rules, independently
    of store.risk_score: +30 per missed (cap 60), +15 if any Due
    instalment is past its due date, +5 per 30 days of the oldest
    missed due date (cap 15). Levels: High >= 60, Medium >= 30."""
    today = datetime.date.today()
    missed = [p for p in loan["payments"] if p["status"] == "Missed"]
    past_due = [p for p in loan["payments"]
                if p["status"] == "Due" and p["due_date"] < today.isoformat()]
    missed_pts = min(60, len(missed) * 30)
    past_due_pts = 15 if past_due else 0
    age_pts = 0
    if missed:
        oldest = min(p["due_date"] for p in missed)
        age_days = max(0, (today - datetime.date.fromisoformat(oldest)).days)
        age_pts = min(15, (age_days // 30) * 5)
    score = min(100, missed_pts + past_due_pts + age_pts)
    return score, "High" if score >= 60 else "Medium" if score >= 30 else "Low", \
        [missed_pts, past_due_pts, age_pts], len(missed), len(past_due)


def test_risk_scores_match_hand_recompute_for_all_seeded_loans():
    rules = client.get("/api/early-warning/scoring-rules").json()
    assert rules["version"] == "2026-12-cycle1"
    assert rules["max_score"] == 100
    assert len(rules["rules"]) == 3
    loans = client.get("/api/loans").json()["loans"]
    assert {l["id"] for l in loans} == {"LN-2001", "LN-2002", "LN-2003", "LN-2004"}
    for loan in loans:
        score, level, pts, n_missed, n_past = _hand_score(loan)
        got = client.get(f"/api/early-warning/risk-score/{loan['id']}").json()
        assert got["risk_score"] == score, (loan["id"], got, score)
        assert got["level"] == level
        assert [c["points"] for c in got["components"]] == pts
        assert sum(c["points"] for c in got["components"]) == score
        assert got["missed_count"] == n_missed
        assert got["past_due_count"] == n_past
    scores = client.get("/api/early-warning/risk-scores").json()["risk_scores"]
    assert [s["risk_score"] for s in scores] == sorted(
        (s["risk_score"] for s in scores), reverse=True)
    assert client.get("/api/early-warning/risk-score/LN-9999").status_code == 404


def test_risk_scores_on_audit_date():
    # Pinned values as of the Cycle 22 audit (Dec 3 UTC / Dec 4 EAT
    # 2026 — the server's local date is UTC). The scores are identical
    # on both dates (no threshold is crossed between them: LN-2002's
    # oldest missed payment is 32 vs 33 days old, LN-2004's 93 vs 94,
    # both still 1 and 3 whole 30-day blocks). These drift with the
    # calendar — see test_risk_scores_match_hand_recompute — so this
    # test only runs on the audit dates; on any other date the
    # hand-recompute test above is the guard.
    if datetime.date.today() not in (datetime.date(2026, 12, 3),
                                     datetime.date(2026, 12, 4)):
        pytest.skip("date-pinned scores only apply on 2026-12-03/04")
    expected = {"LN-2001": (0, "Low"), "LN-2002": (50, "Medium"),
                "LN-2003": (15, "Low"), "LN-2004": (90, "High")}
    for loan_id, (score, level) in expected.items():
        got = client.get(f"/api/early-warning/risk-score/{loan_id}").json()
        assert (got["risk_score"], got["level"]) == (score, level), loan_id


# --- Watchlist transitions + recovery on a fresh loan -------------------------

def test_watchlist_green_amber_red_recovery_with_scores():
    app = _create_application(requested_amount=600000, down_payment=120000,
                              monthly_income=80000)
    _approve(app["id"], value=800000)
    r = client.post("/api/loans", json={"application_id": app["id"]})
    assert r.status_code == 201, r.text
    loan = r.json()["loan"]
    loan_id = loan["id"]
    assert loan["watchlist"] == "Green"
    p1, p2 = loan["payments"][0]["id"], loan["payments"][1]["id"]

    def mark(pid, status):
        r = client.post(f"/api/loans/{loan_id}/payments",
                        json={"payment_id": pid, "status": status})
        assert r.status_code == 200, r.text
        return r.json()["loan"]

    def risk():
        return client.get(f"/api/early-warning/risk-score/{loan_id}").json()

    loan = mark(p1, "Missed")
    assert loan["watchlist"] == "Amber"
    assert "One missed payment" in loan["watch_reasons"]
    assert (risk()["risk_score"], risk()["level"]) == (30, "Medium")
    loan = mark(p2, "Missed")
    assert loan["watchlist"] == "Red"
    assert "Two or more missed payments" in loan["watch_reasons"]
    assert (risk()["risk_score"], risk()["level"]) == (60, "High")
    loan = mark(p1, "Paid")
    assert loan["watchlist"] == "Amber"
    loan = mark(p2, "Paid")
    assert loan["watchlist"] == "Green"
    assert not any("missed" in x.lower() for x in loan["watch_reasons"])
    assert (risk()["risk_score"], risk()["level"]) == (0, "Low")
    assert client.post(f"/api/loans/{loan_id}/payments",
                       json={"payment_id": "NOPE", "status": "Missed"}
                       ).status_code == 404
    assert client.post("/api/loans/LN-9999/payments",
                       json={"payment_id": p1, "status": "Missed"}
                       ).status_code == 404


# --- Alert acknowledge ----------------------------------------------------------

def test_alert_acknowledge_persists_and_is_idempotent():
    al = client.get("/api/alerts/AL-02").json()["alert"]
    assert al["acknowledged"] is False
    r = client.post("/api/alerts/AL-02/acknowledge")
    assert r.status_code == 200, r.text
    assert r.json()["alert"]["acknowledged"] is True
    assert client.get("/api/alerts/AL-02").json()["alert"]["acknowledged"] is True
    r = client.post("/api/alerts/AL-02/acknowledge")
    assert r.status_code == 200, r.text
    assert r.json()["alert"]["acknowledged"] is True
    unacked = client.get("/api/alerts", params={"acknowledged": False}).json()["alerts"]
    assert all(a["id"] != "AL-02" for a in unacked)
    assert client.post("/api/alerts/AL-9999/acknowledge").status_code == 404


# --- No new endpoints ---------------------------------------------------------

def test_openapi_counts_unchanged():
    spec = client.get("/openapi.json").json()
    assert len(spec["paths"]) == 76
    assert sum(len(v) for v in spec["paths"].values()) == 95
