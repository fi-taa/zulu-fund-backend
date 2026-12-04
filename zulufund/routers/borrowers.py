"""Borrowers."""

from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException

from .. import store
from ..schemas import Borrower, BorrowerCreate, BorrowerUpdate

router = APIRouter(prefix="/api/borrowers", tags=["borrowers"])


@router.get("")
def list_borrowers():
    return {"borrowers": store.get_borrowers()}


@router.post("", status_code=201)
def create_borrower(body: BorrowerCreate):
    # Cycle 21 (live sweep): a supplied id that already exists used to
    # silently OVERWRITE the stored borrower — save_borrower upserts —
    # resetting its totals to 0 and its watchlist to Green. Products
    # and appraisals already 409 on a duplicate id; borrowers now do
    # the same.
    if body.id and store.get_borrower(body.id) is not None:
        raise HTTPException(status_code=409, detail=f"Borrower {body.id} already exists")
    borrower = Borrower(
        id=body.id or f"BR-{int(time.time() * 1000)}", name=body.name,
        phone=body.phone, email=body.email, location=body.location,
        total_borrowed=0, active_loans=0, missed_payments=0,
        watchlist="Green", joined_at=store._today())
    store.save_borrower(borrower)
    return {"borrower": borrower}


@router.get("/{borrower_id}")
def get_borrower(borrower_id: str):
    b = store.get_borrower(borrower_id)
    if b is None:
        raise HTTPException(status_code=404, detail="Borrower not found")
    loans = [l for l in store.get_loans() if l.borrower_name == b.name]
    applications = [a for a in store.get_applications() if a.applicant_name == b.name]
    return {"borrower": b, "loans": loans, "applications": applications}


@router.patch("/{borrower_id}")
def update_borrower(borrower_id: str, patch: BorrowerUpdate):
    existing = store.get_borrower(borrower_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Borrower not found")
    data = existing.model_dump()
    for k, v in patch.model_dump(exclude_none=True).items():
        data[k] = v
    updated = Borrower.model_validate(data)
    store.save_borrower(updated)
    return {"borrower": updated}
