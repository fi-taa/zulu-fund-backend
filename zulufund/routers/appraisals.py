"""Appraisals router."""

from __future__ import annotations

import time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from .. import store
from ..schemas import (
    Appraisal,
    AppraisalCreate,
    AppraisalResponse,
    AppraisalUpdate,
    DemoUser,
)
from ..security import require_roles

router = APIRouter(prefix="/api/appraisals", tags=["appraisals"])


@router.get("")
def list_appraisals():
    return {"appraisals": store.list_appraisals_lite()}


@router.post("", response_model=AppraisalResponse, status_code=201)
def create_appraisal(
    body: AppraisalCreate,
    _user: Annotated[DemoUser | None, Depends(require_roles("Officer", "Appraiser"))],
):
    if store.get_application(body.application_id) is None:
        raise HTTPException(status_code=404, detail="Application not found")
    if body.id and store.get_appraisal(body.id) is not None:
        raise HTTPException(status_code=409, detail=f"Appraisal {body.id} already exists")
    appraisal = Appraisal(
        id=body.id or f"APR-{int(time.time() * 1000)}",
        application_id=body.application_id,
        property_type=body.property_type,
        location=body.location,
        size_sqm=body.size_sqm,
        condition=body.condition,
        comparables=body.comparables,
        estimated_value=body.estimated_value,
        basis=body.basis,
        valuation_date=body.valuation_date,
        confidence=body.confidence,
        status=body.status,
    )
    store.save_appraisal(appraisal)
    store.log_audit("Officer", "Appraisal created", "appraisal", appraisal.id,
                    f"For application {body.application_id} — estimated "
                    f"ETB {body.estimated_value:,.0f} ({body.status}).",
                    details=f"application_id={body.application_id}")
    return {"appraisal": appraisal}


@router.get("/{appraisal_id}", response_model=AppraisalResponse)
def get_appraisal(appraisal_id: str):
    appraisal = store.get_appraisal(appraisal_id)
    if appraisal is None:
        raise HTTPException(status_code=404, detail="Appraisal not found")
    return {"appraisal": appraisal}


@router.patch("/{appraisal_id}", response_model=AppraisalResponse)
def update_appraisal(
    appraisal_id: str,
    patch: AppraisalUpdate,
    _user: Annotated[DemoUser | None, Depends(require_roles("Officer", "Appraiser"))],
):
    existing = store.get_appraisal(appraisal_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Appraisal not found")
    old_status = existing.status
    data = existing.model_dump()
    for key, value in patch.model_dump(exclude_none=True).items():
        data[key] = value
    updated = Appraisal.model_validate(data)
    store.save_appraisal(updated)
    if updated.status != old_status:
        # PATCH is the other way an appraisal reaches Done besides the
        # /complete endpoint — the completion must be audited either way.
        if updated.status == "Done":
            store.log_audit(
                "Appraiser", "Appraisal completed", "appraisal", appraisal_id,
                f"Valued at ETB {updated.estimated_value:,.0f} "
                f"({updated.confidence} confidence, {updated.basis}).",
                details=f"status: {old_status} -> Done")
        else:
            store.log_audit(
                "Appraiser", "Appraisal status changed", "appraisal", appraisal_id,
                f"Estimated ETB {updated.estimated_value:,.0f}.",
                details=f"status: {old_status} -> {updated.status}")
    return {"appraisal": updated}


@router.post("/{appraisal_id}/complete", response_model=AppraisalResponse)
def complete_appraisal(
    appraisal_id: str,
    _user: Annotated[DemoUser | None, Depends(require_roles("Officer", "Appraiser"))],
):
    appraisal = store.complete_appraisal(appraisal_id)
    if appraisal is None:
        raise HTTPException(status_code=404, detail="Appraisal not found")
    return {"appraisal": appraisal}


@router.get("/{appraisal_id}/comparables")
def list_comparables(appraisal_id: str):
    a = store.get_appraisal(appraisal_id)
    if a is None:
        raise HTTPException(status_code=404, detail="Appraisal not found")
    return {"comparables": a.comparables}


@router.post("/{appraisal_id}/comparables", response_model=AppraisalResponse, status_code=201)
def add_comparable(appraisal_id: str, body: dict):
    from ..schemas import ComparableSale
    a = store.get_appraisal(appraisal_id)
    if a is None:
        raise HTTPException(status_code=404, detail="Appraisal not found")
    try:
        price = float(body.get("price", 0))
        distance = float(body.get("distance_km", 0))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="price and distance_km must be numbers")
    if price <= 0:
        raise HTTPException(status_code=400, detail="price must be greater than 0")
    if distance < 0:
        raise HTTPException(status_code=400, detail="distance_km must be 0 or more")
    comp = ComparableSale(id=body.get("id") or f"c-{int(time.time() * 1000)}",
                          address=body.get("address", ""), sale_date=body.get("sale_date", ""),
                          price=price, distance_km=distance)
    if any(c.id == comp.id for c in a.comparables):
        raise HTTPException(status_code=409, detail=f"Comparable {comp.id} already exists")
    a.comparables.append(comp)
    store.save_appraisal(a)
    return {"appraisal": a}


@router.delete("/comparables/{comparable_id}")
def delete_comparable(comparable_id: str):
    for a in store.get_appraisals():
        before = len(a.comparables)
        a.comparables = [c for c in a.comparables if c.id != comparable_id]
        if len(a.comparables) != before:
            store.save_appraisal(a)
            return {"deleted": comparable_id}
    raise HTTPException(status_code=404, detail="Comparable not found")
