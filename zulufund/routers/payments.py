"""Payments across the whole loan book (derived from loan schedules)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from .. import store
from ..schemas import DemoUser, PaymentMarkRequest
from ..security import require_roles

router = APIRouter(prefix="/api/payments", tags=["payments"])


def _find(payment_id: str):
    for loan in store.get_loans():
        for p in loan.payments:
            if p.id == payment_id:
                return loan, p
    return None, None


@router.get("")
def list_payments(status: str | None = None):
    payments = store.all_payments()
    if status:
        payments = [x for x in payments if x["payment"]["status"] == status]
    return {"payments": payments, "count": len(payments)}


@router.get("/upcoming")
def upcoming_payments():
    return {"payments": [x for x in store.all_payments() if x["payment"]["status"] in ("Due", "Upcoming")]}


@router.get("/overdue")
def overdue_payments():
    return {"payments": [x for x in store.all_payments() if x["payment"]["status"] == "Missed"]}


@router.get("/{payment_id}")
def get_payment(payment_id: str):
    loan, p = _find(payment_id)
    if p is None:
        raise HTTPException(status_code=404, detail="Payment not found")
    return {"loan_id": loan.id, "borrower_name": loan.borrower_name, "payment": p}


@router.post("", status_code=201)
def create_payment(body: dict):
    # Demo: a manual payment record is applied by marking the matching
    # scheduled payment Paid. Requires loan_id + payment_id.
    loan_id, payment_id = body.get("loan_id"), body.get("payment_id")
    if not loan_id or not payment_id:
        raise HTTPException(status_code=400, detail="loan_id and payment_id are required")
    loan = store.mark_payment(loan_id, payment_id, "Paid",
                              actor=body.get("actor", "Officer"),
                              note=body.get("note", ""))
    if loan is None:
        raise HTTPException(status_code=404, detail="Loan or payment not found")
    return {"loan": loan}


@router.post("/{payment_id}/mark")
def mark_payment(
    payment_id: str,
    body: PaymentMarkRequest,
    _user: Annotated[DemoUser | None, Depends(require_roles("Officer"))] = None,
):
    if body.payment_id != payment_id:
        raise HTTPException(status_code=400, detail="payment_id in the body must match the URL")
    loan, p = _find(payment_id)
    if p is None:
        raise HTTPException(status_code=404, detail="Payment not found")
    updated = store.mark_payment(loan.id, payment_id, body.status,
                                 actor=body.actor, note=body.note)
    return {"loan": updated}
