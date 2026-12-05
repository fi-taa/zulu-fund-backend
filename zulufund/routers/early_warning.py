"""Early warning: watchlist, alerts, risk scores, follow-ups."""

from __future__ import annotations

import time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from .. import store
from ..schemas import DemoUser, FollowUp, FollowUpCreate
from ..security import require_roles

router = APIRouter(tags=["early-warning"])


@router.get("/api/early-warning/watchlist")
def watchlist():
    loans = [l for l in store.get_loans() if l.watchlist != "Green"]
    return {"watchlist": loans, "count": len(loans)}


@router.get("/api/early-warning/scoring-rules")
def scoring_rules():
    """The risk-score rules, so officers (and the frontend) can see exactly
    how a score is built. Mirrors store.RISK_SCORING_RULES / RISK_LEVELS."""
    return {"version": store.RISK_SCORING_VERSION,
            "rules": store.RISK_SCORING_RULES,
            "levels": store.RISK_LEVELS,
            "max_score": 100}


@router.get("/api/early-warning/risk-scores")
def risk_scores():
    scores = store.risk_scores()
    return {"risk_scores": scores, "count": len(scores)}


@router.get("/api/early-warning/risk-score/{loan_id}")
def risk_score(loan_id: str):
    result = store.risk_score(loan_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Loan not found")
    return result


@router.get("/api/alerts")
def list_alerts(acknowledged: bool | None = None):
    alerts = store.get_alerts()
    if acknowledged is not None:
        alerts = [a for a in alerts if a.acknowledged == acknowledged]
    return {"alerts": alerts, "count": len(alerts)}


@router.get("/api/alerts/{alert_id}")
def get_alert(alert_id: str):
    a = store.get_alert(alert_id)
    if a is None:
        raise HTTPException(status_code=404, detail="Alert not found")
    return {"alert": a}


@router.post("/api/alerts/{alert_id}/acknowledge")
def acknowledge_alert(
    alert_id: str,
    _user: Annotated[DemoUser | None, Depends(require_roles("Officer"))] = None,
):
    a = store.get_alert(alert_id)
    if a is None:
        raise HTTPException(status_code=404, detail="Alert not found")
    a.acknowledged = True
    store.save_alert(a)
    return {"alert": a}


@router.get("/api/follow-ups")
def list_followups(loan_id: str | None = None,
                   application_id: str | None = None):
    # Cycle 11: the query filters were declared by the frontend but
    # silently ignored — every call returned all follow-ups. Both
    # filters are ANDed; with neither given the full list is returned.
    followups = store.get_followups()
    if loan_id is not None:
        followups = [f for f in followups if f.loan_id == loan_id]
    if application_id is not None:
        followups = [f for f in followups if f.application_id == application_id]
    return {"follow_ups": followups}


@router.post("/api/follow-ups", status_code=201)
def create_followup(body: FollowUpCreate):
    # Cycle 18 (live sweep): a follow-up used to be created for any
    # loan_id / application_id, even one that does not exist — the
    # record was orphaned, never surfaced on any loan or application,
    # and only polluted the follow-ups list. Every other create that
    # names a parent (appraisal, loan booking, milestone) 404s on an
    # unknown parent; follow-ups now do the same.
    if body.loan_id is not None and store.get_loan(body.loan_id) is None:
        raise HTTPException(status_code=404, detail=f"Loan {body.loan_id} not found")
    if body.application_id is not None and store.get_application(body.application_id) is None:
        raise HTTPException(status_code=404, detail=f"Application {body.application_id} not found")
    fu = FollowUp(
        id=f"FU-{int(time.time() * 1000)}", loan_id=body.loan_id,
        application_id=body.application_id, text=body.text,
        next_action=body.next_action, created_at=store._today(),
        author=body.author, done=False)
    store.save_followup(fu)
    return {"follow_up": fu}
