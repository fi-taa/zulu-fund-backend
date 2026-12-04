"""Loan sizer — pure calculation plus saved scenarios."""

from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException

from .. import store
from ..schemas import SizerRequest, SizerResponse, SizerScenario, SizerScenarioCreate

router = APIRouter(prefix="/api/sizer", tags=["sizer"])


@router.post("/calculate", response_model=SizerResponse)
def calculate(body: SizerRequest):
    return store.sizer_calculate(body.principal, body.annual_rate_pct, body.years,
                                 body.extra_monthly_payment, body.grace_years)


@router.get("/scenarios")
def list_scenarios():
    return {"scenarios": store.get_scenarios()}


@router.post("/scenarios", status_code=201)
def create_scenario(body: SizerScenarioCreate):
    # Financed amount, floored at 0 like the loan booking rule: a down
    # payment above the amount finances nothing, it does not finance a
    # negative principal (Cycle 5 — previously the sizer got a negative
    # principal and silently returned a 0-payment scenario).
    # Cycle 6: the saved grace_years is part of the scenario — the
    # stored monthly_payment is the post-grace payment for that grace.
    calc = store.sizer_calculate(max(0, body.amount - body.down_payment),
                                 body.rate, body.years, body.extra,
                                 body.grace_years)
    scenario = SizerScenario(
        id=f"SC-{int(time.time() * 1000)}", label=body.label, amount=body.amount,
        down_payment=body.down_payment, rate=body.rate, years=body.years,
        extra=body.extra, grace_years=body.grace_years,
        monthly_payment=round(calc["monthly_payment"], 2))
    store.save_scenario(scenario)
    return {"scenario": scenario}


@router.get("/scenarios/{scenario_id}")
def get_scenario(scenario_id: str):
    sc = store.get_scenario(scenario_id)
    if sc is None:
        raise HTTPException(status_code=404, detail="Scenario not found")
    return {"scenario": sc}


@router.delete("/scenarios/{scenario_id}")
def delete_scenario(scenario_id: str):
    if not store.delete_scenario(scenario_id):
        raise HTTPException(status_code=404, detail="Scenario not found")
    return {"deleted": scenario_id}


@router.post("/scenarios/{scenario_id}/compare")
def compare_scenario(scenario_id: str, body: SizerRequest):
    sc = store.get_scenario(scenario_id)
    if sc is None:
        raise HTTPException(status_code=404, detail="Scenario not found")
    # Cycle 6: the saved side re-runs with the scenario's own stored
    # grace_years — before this the compare always ran the saved side
    # no-grace, so a grace scenario compared as if it had no grace.
    saved = store.sizer_calculate(max(0, sc.amount - sc.down_payment),
                                  sc.rate, sc.years, sc.extra, sc.grace_years)
    other = store.sizer_calculate(body.principal, body.annual_rate_pct, body.years,
                                  body.extra_monthly_payment, body.grace_years)
    return {"saved": {"label": sc.label, **saved}, "other": other,
            "monthly_difference": round(other["monthly_payment"] - saved["monthly_payment"], 2)}
