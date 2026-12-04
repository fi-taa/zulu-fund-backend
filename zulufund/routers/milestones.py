"""Disbursement milestones — staged DBE disbursement (Cycle 1).

DBE project loans are not released in one lump sum: money is released
in tranches against verified project milestones (machinery delivered,
construction stage complete, first production batch sold). Each
tranche moves Pending -> Verified -> Disbursed; Rejected is terminal.
The sum of all non-rejected tranches for a loan may never exceed the
loan principal, and a tranche can only be disbursed after verification.
Every transition is written to the audit trail.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from .. import store
from ..schemas import (
    MilestoneActionRequest,
    MilestoneCreate,
    MilestoneVerifyRequest,
)

router = APIRouter(tags=["milestones"])


@router.get("/api/loans/{loan_id}/milestones")
def list_milestones(loan_id: str):
    if store.get_loan(loan_id) is None:
        raise HTTPException(status_code=404, detail="Loan not found")
    milestones = store.get_milestones(loan_id)
    return {"milestones": milestones, **store.milestone_totals(loan_id)}


@router.post("/api/loans/{loan_id}/milestones", status_code=201)
def create_milestone(loan_id: str, body: MilestoneCreate):
    try:
        milestone = store.create_milestone(
            loan_id, body.title, body.amount_etb,
            due_date=body.due_date, note=body.note, actor=body.actor)
    except KeyError:
        raise HTTPException(status_code=404, detail="Loan not found")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"milestone": milestone}


@router.get("/api/milestones/{milestone_id}")
def get_milestone(milestone_id: str):
    milestone = store.get_milestone(milestone_id)
    if milestone is None:
        raise HTTPException(status_code=404, detail="Milestone not found")
    return {"milestone": milestone}


@router.post("/api/milestones/{milestone_id}/verify")
def verify_milestone(milestone_id: str, body: MilestoneVerifyRequest):
    try:
        milestone = store.verify_milestone(milestone_id, body.verified_by, body.note)
    except KeyError:
        raise HTTPException(status_code=404, detail="Milestone not found")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"milestone": milestone}


@router.post("/api/milestones/{milestone_id}/disburse")
def disburse_milestone(milestone_id: str, body: MilestoneActionRequest | None = None):
    actor = body.actor if body else "Officer"
    note = body.note if body else ""
    try:
        milestone = store.disburse_milestone(milestone_id, actor=actor, note=note)
    except KeyError:
        raise HTTPException(status_code=404, detail="Milestone not found")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"milestone": milestone}


@router.post("/api/milestones/{milestone_id}/reject")
def reject_milestone(milestone_id: str, body: MilestoneActionRequest | None = None):
    actor = body.actor if body else "Officer"
    note = body.note if body else ""
    try:
        milestone = store.reject_milestone(milestone_id, actor=actor, note=note)
    except KeyError:
        raise HTTPException(status_code=404, detail="Milestone not found")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"milestone": milestone}
