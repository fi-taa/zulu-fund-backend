"""Audit trail — append-only record of who did what, when (Cycle 1).

Entries are written by the store whenever a decision, appraisal
completion, loan booking, payment change, document change or milestone
event happens. The API only reads them: there is no update or delete
endpoint, and the seed contains only entries for events already
recorded in the demo data (one decision, four loan bookings).
"""

from __future__ import annotations

from typing import Annotated
from fastapi import APIRouter, HTTPException, Query, Depends
from ..document_visibility import visible_events
from ..schemas import DemoUser
from ..security import get_current_user

Viewer = Annotated[DemoUser | None, Depends(get_current_user)]

from .. import store

router = APIRouter(tags=["audit"])


@router.get("/api/audit-log",
              description="List audit entries. The `action` filter is an "
              "exact match against the stored display string — e.g. "
              "`Loan booked`, not `loan_booked` — see backend/README.md "
              "for the full list of action strings.")
def list_audit(user: Viewer, entity_type: str | None = None, entity_id: str | None = None,
               action: str | None = Query(
                   default=None,
                   description="Exact match on the audit action display "
                   "string, e.g. 'Loan booked' or 'Decision: Approved'. "
                   "Snake-case values such as 'loan_booked' match nothing."),
               limit: int = 100):
    entries = store.list_audit(entity_type=entity_type, entity_id=entity_id,
                               action=action, limit=limit)
    entries = visible_events(entries, user)
    return {"audit_log": entries, "count": len(entries)}


@router.get("/api/audit-log/{entry_id}")
def get_audit_entry(entry_id: str, user: Viewer):
    entry = store.get_audit(entry_id)
    if entry is None or not visible_events([entry], user):
        raise HTTPException(status_code=404, detail="Audit entry not found")
    return {"audit_entry": entry}


@router.get("/api/applications/{app_id}/audit")
def application_audit(app_id: str, user: Viewer):
    if store.get_application(app_id) is None:
        raise HTTPException(status_code=404, detail="Application not found")
    # Appraisal events belong to this application (mirroring the loan
    # audit, which merges payment + milestone events): the trail for
    # an application is incomplete without them — Cycle 23 found
    # "Appraisal created/completed" missing here. The merge lives in
    # the store (Cycle 27): it orders by (date, insertion sequence),
    # so same-day appraisal events interleave with the application's
    # own entries in true event order instead of grouping by source.
    entries = store.application_audit_entries(app_id)
    entries = visible_events(entries, user)
    return {"audit_log": entries, "count": len(entries)}


@router.get("/api/loans/{loan_id}/audit")
def loan_audit(loan_id: str, user: Viewer):
    if store.get_loan(loan_id) is None:
        raise HTTPException(status_code=404, detail="Loan not found")
    # Payment and milestone events carry the loan id in details. The
    # merge lives in the store (Cycle 27) for the same ordering reason
    # as the application audit above.
    entries = store.loan_audit_entries(loan_id)
    entries = visible_events(entries, user)
    return {"audit_log": entries, "count": len(entries)}
