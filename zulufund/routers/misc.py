"""Dashboard, reports, settings, users, notifications."""

from __future__ import annotations

import csv
import io
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse

from .. import store
from ..schemas import DemoUser, FundSettings, Role
from ..security import require_roles

router = APIRouter(tags=["dashboard", "reports", "settings", "users", "notifications"])


# Dashboard
@router.get("/api/dashboard/stats")
def dashboard_stats():
    return store.dashboard_stats()


@router.get("/api/dashboard/due-today")
def due_today():
    # "Due today" means a Due instalment whose due date has arrived
    # (due_date <= today), not every instalment ever marked Due.
    today = store._today()
    return {"payments": [x for x in store.all_payments()
                         if x["payment"]["status"] == "Due"
                         and x["payment"]["due_date"] <= today]}


@router.get("/api/dashboard/pending")
def pending():
    apps = store.get_applications()
    return {"applications": [a for a in apps if a.status != "Decided"],
            "appraisals": [a for a in store.get_appraisals() if a.status != "Done"]}


@router.get("/api/dashboard/at-risk")
def at_risk():
    return {"loans": [l for l in store.get_loans() if l.watchlist != "Green"]}


# Reports
@router.get("/api/reports")
def list_reports():
    return {"reports": store.get_reports()}


@router.get("/api/reports/summary")
def reports_summary():
    stats = store.dashboard_stats()
    reports = store.get_reports()
    return {"stats": stats, "reports": reports,
            "total_disbursed": sum(r.total_disbursed for r in reports),
            # Cycle 23: live cash disbursed (Disbursed tranches), next
            # to the static seeded reports' booked-principal total
            # above — the two are different figures, see dashboard_stats.
            "total_disbursed_etb": stats["total_disbursed_etb"]}


@router.get("/api/reports/{report_id}")
def get_report(report_id: str):
    r = store.get_report(report_id)
    if r is None:
        raise HTTPException(status_code=404, detail="Report not found")
    return {"report": r}


@router.get("/api/reports/{report_id}/export", response_class=PlainTextResponse)
def export_report(report_id: str):
    r = store.get_report(report_id)
    if r is None:
        raise HTTPException(status_code=404, detail="Report not found")
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "title", "period", "total_applications", "approved", "total_disbursed", "missed_payments", "at_risk_loans"])
    w.writerow([r.id, r.title, r.period, r.total_applications, r.approved, r.total_disbursed, r.missed_payments, r.at_risk_loans])
    return PlainTextResponse(buf.getvalue(), media_type="text/csv",
                             headers={"Content-Disposition": f"attachment; filename={r.id}.csv"})


def _csv_response(filename: str, header: list[str], rows: list[list]) -> PlainTextResponse:
    """Build a CSV download from live store data (not the static seed reports)."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    w.writerows(rows)
    return PlainTextResponse(buf.getvalue(), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/api/reports/export/loans.csv", response_class=PlainTextResponse)
def export_loans_csv():
    rows = []
    for loan in store.get_loans():
        totals = store.milestone_totals(loan.id)
        rows.append([loan.id, loan.borrower_name, loan.application_id, loan.principal,
                     loan.annual_rate_pct, loan.term_years, loan.start_date,
                     loan.monthly_payment, loan.watchlist,
                     sum(1 for p in loan.payments if p.status == "Missed"),
                     sum(1 for p in loan.payments if p.status == "Paid"),
                     totals["total_disbursed_etb"], loan.disbursement_stage or ""])
    return _csv_response("loans.csv",
        ["loan_id", "borrower_name", "application_id", "principal_etb", "annual_rate_pct",
         "term_years", "start_date", "monthly_payment_etb", "watchlist", "missed_payments",
         "paid_payments", "disbursed_etb", "disbursement_stage"], rows)


@router.get("/api/reports/export/applications.csv", response_class=PlainTextResponse)
def export_applications_csv():
    rows = [[a.id, a.applicant_name, a.sector or "", a.project_name or "",
             a.requested_amount, a.status,
             a.decision.outcome if a.decision else "",
             a.decision.decided_by if a.decision else "",
             a.decision.decided_at if a.decision else "", a.created_at]
            for a in store.get_applications()]
    return _csv_response("applications.csv",
        ["application_id", "applicant_name", "sector", "project_name", "requested_amount_etb",
         "status", "decision", "decided_by", "decided_at", "created_at"], rows)


@router.get("/api/reports/export/payments.csv", response_class=PlainTextResponse)
def export_payments_csv():
    rows = [[x["loan_id"], x["borrower_name"], x["payment"]["id"], x["payment"]["due_date"],
             x["payment"]["amount"], x["payment"]["status"],
             x["payment"]["paid_date"] or "",
             "yes" if x["payment"]["interest_only"] else "no"]
            for x in store.all_payments()]
    return _csv_response("payments.csv",
        ["loan_id", "borrower_name", "payment_id", "due_date", "amount_etb", "status",
         "paid_date", "interest_only"], rows)


# Settings
@router.get("/api/settings")
def get_settings():
    return {"settings": store.get_settings()}


@router.put("/api/settings")
def update_settings(
    body: FundSettings,
    _user: Annotated[DemoUser | None, Depends(require_roles("Officer"))],
):
    return {"settings": store.save_settings(body)}


# Users
@router.get("/api/users")
def list_users(_user: Annotated[DemoUser | None, Depends(require_roles("Officer"))] = None):
    return {"users": store.get_users()}


@router.get("/api/users/{user_id}")
def get_user(
    user_id: str,
    _user: Annotated[DemoUser | None, Depends(require_roles("Officer"))] = None,
):
    u = store.get_user(user_id)
    if u is None:
        raise HTTPException(status_code=404, detail="User not found")
    return {"user": u}


@router.patch("/api/users/{user_id}/role")
def set_user_role(
    user_id: str,
    body: dict,
    _user: Annotated[DemoUser | None, Depends(require_roles("Officer"))] = None,
):
    u = store.get_user(user_id)
    if u is None:
        raise HTTPException(status_code=404, detail="User not found")
    role = body.get("role")
    if role not in ("Borrower", "Officer", "Appraiser"):
        raise HTTPException(status_code=400, detail="role must be Borrower, Officer or Appraiser")
    u.role = role  # type: ignore[assignment]
    store.save_user(u)
    return {"user": u}


# Notifications
@router.get("/api/notifications")
def list_notifications(unread_only: bool = False):
    notes = store.get_notifications()
    if unread_only:
        notes = [n for n in notes if not n.read]
    return {"notifications": notes, "unread": sum(1 for n in notes if not n.read)}


@router.post("/api/notifications/{notification_id}/read")
def mark_notification_read(notification_id: str):
    n = store.get_notification(notification_id)
    if n is None:
        raise HTTPException(status_code=404, detail="Notification not found")
    n.read = True
    store.save_notification(n)
    return {"notification": n}


@router.post("/api/notifications/read-all")
def mark_all_read():
    for n in store.get_notifications():
        n.read = True
        store.save_notification(n)
    return {"notifications": store.get_notifications()}
