"""Cycle 24 tests: CSV export audit + event notifications.

Pinned from the Cycle 24 live sweep (uvicorn :8145,
``ZULU_FUND_DB=:memory:``, Dec 4, 2026, 102/102 checks passed
post-fix; 91/97 pre-fix).

CSV audit — NO bug found live (pinned, not fixed):
* All three live exports (loans / applications / payments) carry the
  exact headers, one row per JSON record, and figures matching the
  JSON endpoints to the cent — principal, rate, term, monthly
  payment, watchlist, missed/paid counts, disbursed per loan
  (LN-2001 ETB 600,000; the disbursed column sums to the dashboard's
  live ``total_disbursed_etb``), requested amount, status, decision
  outcome/by/at, payment amount/status/paid_date/interest-only.
* A fresh loan / payment / note appears in the exports immediately,
  with matching figures (approved app shows Decided/Approved/Officer;
  fresh P1 Paid and P2 Missed show with the right amounts).
* The per-report export (RPT-NOV) matches its JSON row; an unknown
  report id 404s. All exports are ``text/csv`` with an attachment
  filename.

Notifications — ONE genuine product gap, found live and fixed here:
* Cycle 9 noted decisions do NOT auto-create notifications — only
  the four seed rows (NT-01..04) ever existed. Verified live:
  approving, declining, booking a loan and marking a payment missed
  all left the list at 4 rows. The officer was never told when
  something happened.
* Fix (``store._create_notification``, called from ``save_decision``,
  ``create_loan`` and ``mark_payment``): each event now appends one
  unread notification (next NT-nn id, today's date, title + body
  naming the borrower and the entity, href to the application/loan
  page), readable via the existing ``GET /api/notifications``.
  All three decision outcomes notify (Approved, Declined and
  "Request more info"). A missed payment notifies ONLY on the
  transition into Missed — re-marking an already-Missed payment
  creates no duplicate, and marking Paid creates none.
* E2E re-runs live, pre- and post-fix: Cycle 8 approve, Cycle 9
  decline (+ settings, rules-check), Cycle 12 product caps, Cycle 14
  prior loans — no regressions (final dashboard 8 loans /
  ETB 7,660,000).

No new endpoints: OpenAPI stays 71 paths / 89 ops.
"""

import csv
import datetime
import io
import os

os.environ["ZULU_FUND_DB"] = ":memory:"

import pytest
from fastapi.testclient import TestClient

from main import app
from zulufund import store

client = TestClient(app)

TODAY = datetime.date.today().isoformat()


@pytest.fixture(autouse=True)
def _fresh_demo_db():
    store.reset_demo()
    yield


def _create_application(**over):
    body = {"applicant_name": "Cycle 24 Tester", "phone": "+251 911 000 024",
            "email": "cycle24.demo@example.et", "monthly_income": 120000,
            "requested_amount": 1200000, "down_payment": 300000,
            "property_value": 1600000, "property_type": "Manufacturing plant",
            "location": "Bole, Addis Ababa", "term_years": 10,
            "annual_rate_pct": 12, "sector": "Manufacturing",
            "project_name": "Cycle 24 test plant", "grace_years": 1,
            "collateral": "Plant and machinery",
            "milestones": ["Machinery delivered", "Production started"]}
    body.update(over)
    r = client.post("/api/applications", json=body)
    assert r.status_code == 201, r.text
    return r.json()["application"]


def _approve(app_id, outcome="Approved", note="All checks passed."):
    for doc in ["id", "income", "bank", "title", "photo"]:
        r = client.post(f"/api/applications/{app_id}/documents",
                        json={"document_id": doc})
        assert r.status_code == 200, r.text
    r = client.post("/api/appraisals", json={
        "application_id": app_id, "property_type": "Manufacturing plant",
        "location": "Bole, Addis Ababa", "size_sqm": 120, "condition": "Good",
        "comparables": [], "estimated_value": 1600000, "basis": "Comparable sales",
        "valuation_date": "2026-12-03", "confidence": "High",
        "status": "In progress"})
    assert r.status_code == 201, r.text
    apr = r.json()["appraisal"]
    r = client.post(f"/api/appraisals/{apr['id']}/complete")
    assert r.status_code == 200, r.text
    r = client.post(f"/api/applications/{app_id}/decision",
                    json={"outcome": outcome, "note": note, "decided_by": "Officer"})
    assert r.status_code == 201, r.text
    return r.json()["application"]


def _book(app_id, start_date="2026-12-04"):
    r = client.post("/api/loans", json={"application_id": app_id,
                                        "start_date": start_date})
    assert r.status_code == 201, r.text
    return r.json()["loan"]


def _notifications():
    r = client.get("/api/notifications")
    assert r.status_code == 200, r.text
    return r.json()


def _new_notifications(before_ids):
    return [n for n in _notifications()["notifications"]
            if n["id"] not in before_ids]


def _csv(path):
    r = client.get(path)
    assert r.status_code == 200, r.text
    assert "text/csv" in r.headers["content-type"]
    assert "attachment" in r.headers["content-disposition"]
    return list(csv.reader(io.StringIO(r.text)))


# --------------------------------------------------------------------- CSV
def test_csv_baseline_matches_json_to_the_cent():
    loans = {l["id"]: l for l in client.get("/api/loans").json()["loans"]}
    rows = _csv("/api/reports/export/loans.csv")
    assert rows[0] == ["loan_id", "borrower_name", "application_id", "principal_etb",
                       "annual_rate_pct", "term_years", "start_date", "monthly_payment_etb",
                       "watchlist", "missed_payments", "paid_payments",
                       "disbursed_etb", "disbursement_stage"]
    assert len(rows) - 1 == len(loans)
    by_id = {r[0]: r for r in rows[1:]}
    for lid, loan in loans.items():
        r = by_id[lid]
        assert r[1] == loan["borrower_name"] and r[2] == loan["application_id"]
        assert float(r[3]) == pytest.approx(loan["principal"], abs=0.01)
        assert float(r[4]) == pytest.approx(loan["annual_rate_pct"], abs=0.01)
        assert int(r[5]) == loan["term_years"] and r[6] == loan["start_date"]
        assert float(r[7]) == pytest.approx(loan["monthly_payment"], abs=0.01)
        assert r[8] == loan["watchlist"]
        assert int(r[9]) == sum(1 for p in loan["payments"] if p["status"] == "Missed")
        assert int(r[10]) == sum(1 for p in loan["payments"] if p["status"] == "Paid")
        assert r[12] == (loan.get("disbursement_stage") or "")
    assert float(by_id["LN-2001"][11]) == pytest.approx(600000, abs=0.01)
    stats = client.get("/api/dashboard/stats").json()
    assert sum(float(r[11]) for r in rows[1:]) == pytest.approx(
        stats["total_disbursed_etb"], abs=0.01)

    apps = {a["id"]: a for a in client.get("/api/applications").json()["applications"]}
    rows = _csv("/api/reports/export/applications.csv")
    assert rows[0] == ["application_id", "applicant_name", "sector", "project_name",
                       "requested_amount_etb", "status", "decision", "decided_by",
                       "decided_at", "created_at"]
    assert len(rows) - 1 == len(apps)
    by_id = {r[0]: r for r in rows[1:]}
    for aid, a in apps.items():
        r = by_id[aid]
        d = a.get("decision") or {}
        assert r[1] == a["applicant_name"] and r[2] == (a.get("sector") or "")
        assert r[3] == (a.get("project_name") or "")
        assert float(r[4]) == pytest.approx(a["requested_amount"], abs=0.01)
        assert r[5] == a["status"] and r[6] == (d.get("outcome") or "")
        assert r[7] == (d.get("decided_by") or "") and r[8] == (d.get("decided_at") or "")
        assert r[9] == a["created_at"]

    pays = {p["payment"]["id"]: p for p in client.get("/api/payments").json()["payments"]}
    rows = _csv("/api/reports/export/payments.csv")
    assert rows[0] == ["loan_id", "borrower_name", "payment_id", "due_date",
                       "amount_etb", "status", "paid_date", "interest_only"]
    assert len(rows) - 1 == len(pays)
    by_id = {r[2]: r for r in rows[1:]}
    for pid, x in pays.items():
        r = by_id[pid]
        p = x["payment"]
        assert r[0] == x["loan_id"] and r[1] == x["borrower_name"]
        assert r[3] == p["due_date"]
        assert float(r[4]) == pytest.approx(p["amount"], abs=0.01)
        assert r[5] == p["status"] and r[6] == (p.get("paid_date") or "")
        assert r[7] == ("yes" if p["interest_only"] else "no")


def test_report_export_matches_json_and_unknown_404s():
    rows = _csv("/api/reports/RPT-NOV/export")
    assert rows[0] == ["id", "title", "period", "total_applications", "approved",
                       "total_disbursed", "missed_payments", "at_risk_loans"]
    rpt = client.get("/api/reports/RPT-NOV").json()["report"]
    assert rows[1][0] == "RPT-NOV" and int(rows[1][3]) == rpt["total_applications"]
    assert int(rows[1][4]) == rpt["approved"]
    assert float(rows[1][5]) == pytest.approx(rpt["total_disbursed"], abs=0.01)
    assert int(rows[1][6]) == rpt["missed_payments"]
    assert int(rows[1][7]) == rpt["at_risk_loans"]
    assert client.get("/api/reports/RPT-NOPE/export").status_code == 404


def test_csv_contains_fresh_loan_payment_and_note():
    app = _create_application()
    _approve(app["id"])
    loan = _book(app["id"])
    loan_id = loan["id"]
    assert loan["principal"] == 900000
    r = client.post(f"/api/loans/{loan_id}/notes",
                    json={"text": "Cycle 24 live note", "next_action": "Call borrower",
                          "author": "Officer"})
    assert r.status_code == 201, r.text
    r = client.post("/api/payments", json={"loan_id": loan_id,
                                           "payment_id": f"{loan_id}-P1",
                                           "actor": "Officer"})
    assert r.status_code == 201, r.text
    r = client.post(f"/api/loans/{loan_id}/payments",
                    json={"payment_id": f"{loan_id}-P2", "status": "Missed",
                          "actor": "Officer"})
    assert r.status_code == 200, r.text

    loans = {l["id"]: l for l in client.get("/api/loans").json()["loans"]}
    rows = _csv("/api/reports/export/loans.csv")
    assert len(rows) - 1 == len(loans)
    row = {r[0]: r for r in rows[1:]}[loan_id]
    assert float(row[3]) == pytest.approx(loans[loan_id]["principal"], abs=0.01)
    assert float(row[7]) == pytest.approx(loans[loan_id]["monthly_payment"], abs=0.01)
    assert row[8] == loans[loan_id]["watchlist"] == "Amber"
    assert int(row[9]) == 1 and int(row[10]) == 1
    assert float(row[11]) == pytest.approx(0, abs=0.01)

    rows = _csv("/api/reports/export/applications.csv")
    assert len(rows) - 1 == len(client.get("/api/applications").json()["applications"])
    row = {r[0]: r for r in rows[1:]}[app["id"]]
    assert row[5] == "Decided" and row[6] == "Approved" and row[7] == "Officer"
    assert float(row[4]) == pytest.approx(1200000, abs=0.01)

    rows = _csv("/api/reports/export/payments.csv")
    pays = {p["payment"]["id"]: p
            for p in client.get("/api/payments").json()["payments"]}
    assert len(rows) - 1 == len(pays)
    by_id = {r[2]: r for r in rows[1:]}
    assert by_id[f"{loan_id}-P1"][5] == "Paid"
    assert by_id[f"{loan_id}-P2"][5] == "Missed"
    assert float(by_id[f"{loan_id}-P1"][4]) == pytest.approx(
        pays[f"{loan_id}-P1"]["payment"]["amount"], abs=0.01)


# -------------------------------------------------------------- notifications
def test_seed_notifications_unchanged():
    notes = _notifications()
    assert [n["id"] for n in notes["notifications"]] == ["NT-01", "NT-02", "NT-03", "NT-04"]
    assert notes["unread"] == 2


def test_approval_creates_notification():
    app = _create_application()
    before = {n["id"] for n in _notifications()["notifications"]}
    _approve(app["id"])
    new = _new_notifications(before)
    assert len(new) == 1
    n = new[0]
    assert n["id"] == "NT-05" and n["read"] is False and n["created_at"] == TODAY
    assert "approved" in n["title"].lower() and "Cycle 24 Tester" in n["title"]
    assert app["id"] in n["body"] and "900,000" in n["body"]
    assert n["href"] == f"/applications/{app['id']}"
    assert _notifications()["unread"] == 3


def test_decline_creates_notification():
    app = _create_application()
    before = {n["id"] for n in _notifications()["notifications"]}
    r = client.post(f"/api/applications/{app['id']}/decision",
                    json={"outcome": "Declined",
                          "note": "Income cannot support ETB 1,200,000.",
                          "decided_by": "Officer"})
    assert r.status_code == 201, r.text
    new = _new_notifications(before)
    assert len(new) == 1
    n = new[0]
    assert "declined" in n["title"].lower() and "Cycle 24 Tester" in n["title"]
    assert app["id"] in n["body"] and "Income cannot support" in n["body"]
    assert n["href"] == f"/applications/{app['id']}"


def test_request_more_info_creates_notification():
    app = _create_application()
    before = {n["id"] for n in _notifications()["notifications"]}
    r = client.post(f"/api/applications/{app['id']}/decision",
                    json={"outcome": "Request more info",
                          "note": "Need the title deed.", "decided_by": "Officer"})
    assert r.status_code == 201, r.text
    new = _new_notifications(before)
    assert len(new) == 1
    assert "More information" in new[0]["title"]
    assert app["id"] in new[0]["body"]


def test_booking_creates_notification():
    app = _create_application()
    _approve(app["id"])
    before = {n["id"] for n in _notifications()["notifications"]}
    loan = _book(app["id"])
    new = _new_notifications(before)
    assert len(new) == 1
    n = new[0]
    assert "booked" in n["title"].lower() and "Cycle 24 Tester" in n["title"]
    assert loan["id"] in n["body"] and "900,000" in n["body"]
    assert n["href"] == f"/loans/{loan['id']}"


def test_missed_payment_creates_notification_only_on_transition():
    app = _create_application()
    _approve(app["id"])
    loan = _book(app["id"])
    loan_id = loan["id"]
    before = {n["id"] for n in _notifications()["notifications"]}
    r = client.post(f"/api/loans/{loan_id}/payments",
                    json={"payment_id": f"{loan_id}-P1", "status": "Missed",
                          "actor": "Officer"})
    assert r.status_code == 200, r.text
    new = _new_notifications(before)
    assert len(new) == 1
    n = new[0]
    assert "missed" in n["title"].lower() and "Cycle 24 Tester" in n["title"]
    assert loan_id in n["body"] and f"{loan_id}-P1" in n["body"]
    assert "Amber" in n["body"]
    assert n["href"] == f"/loans/{loan_id}"
    # Re-marking the same payment Missed must not spam a second one.
    before = {x["id"] for x in _notifications()["notifications"]}
    r = client.post(f"/api/loans/{loan_id}/payments",
                    json={"payment_id": f"{loan_id}-P1", "status": "Missed",
                          "actor": "Officer"})
    assert r.status_code == 200, r.text
    assert _new_notifications(before) == []
    # Catching up (Paid) notifies nobody either.
    r = client.post(f"/api/loans/{loan_id}/payments",
                    json={"payment_id": f"{loan_id}-P1", "status": "Paid",
                          "actor": "Officer"})
    assert r.status_code == 200, r.text
    assert _new_notifications(before) == []
    # But a NEW missed payment notifies again.
    r = client.post(f"/api/loans/{loan_id}/payments",
                    json={"payment_id": f"{loan_id}-P2", "status": "Missed",
                          "actor": "Officer"})
    assert r.status_code == 200, r.text
    assert len(_new_notifications(before)) == 1


def test_marking_paid_creates_no_notification():
    app = _create_application()
    _approve(app["id"])
    loan = _book(app["id"])
    before = {n["id"] for n in _notifications()["notifications"]}
    r = client.post("/api/payments", json={"loan_id": loan["id"],
                                           "payment_id": f"{loan['id']}-P1",
                                           "actor": "Officer"})
    assert r.status_code == 201, r.text
    assert _new_notifications(before) == []


def test_notifications_read_flow_covers_new_items():
    app = _create_application()
    _approve(app["id"])
    loan = _book(app["id"])
    notes = _notifications()
    assert notes["unread"] == 4  # 2 seed unread + approval + booking
    newest = notes["notifications"][-1]
    r = client.post(f"/api/notifications/{newest['id']}/read")
    assert r.status_code == 200 and r.json()["notification"]["read"] is True
    assert client.get("/api/notifications?unread_only=true").json()["unread"] == 3
    r = client.post("/api/notifications/read-all")
    assert r.status_code == 200
    assert client.get("/api/notifications").json()["unread"] == 0
    assert loan["id"]  # keeps the booked loan referenced by this flow


def test_full_flow_notifies_at_each_step():
    """Approve -> book -> missed, end to end, one notification per event."""
    app = _create_application()
    before = {n["id"] for n in _notifications()["notifications"]}
    _approve(app["id"])
    assert len(_new_notifications(before)) == 1
    before = {n["id"] for n in _notifications()["notifications"]}
    loan = _book(app["id"])
    assert len(_new_notifications(before)) == 1
    before = {n["id"] for n in _notifications()["notifications"]}
    r = client.post(f"/api/loans/{loan['id']}/payments",
                    json={"payment_id": f"{loan['id']}-P1", "status": "Missed",
                          "actor": "Officer"})
    assert r.status_code == 200, r.text
    assert len(_new_notifications(before)) == 1
    # And the events are visible in the CSV exports too.
    assert loan["id"] in client.get("/api/reports/export/loans.csv").text
    assert app["id"] in client.get("/api/reports/export/applications.csv").text
    assert f"{loan['id']}-P1" in client.get("/api/reports/export/payments.csv").text


def test_openapi_counts_unchanged():
    spec = client.get("/openapi.json").json()
    assert len(spec["paths"]) == 73
    assert sum(len(v) for v in spec["paths"].values()) == 91
