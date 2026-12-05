"""Loans & payments router (early warning / loan book)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from .. import store
from ..access import assert_borrower_owns_loan, scope_loans
from ..schemas import DemoUser, LoanCreate, LoanResponse, LoanScheduleResponse, NoteRequest, PaymentMarkRequest
from ..security import get_current_user, require_roles

router = APIRouter(prefix="/api/loans", tags=["loans"])


@router.get("")
def list_loans(user: Annotated[DemoUser | None, Depends(get_current_user)] = None):
    return {"loans": scope_loans(store.list_loans_lite(), user)}


@router.post("", response_model=LoanResponse, status_code=201)
def create_loan(
    body: LoanCreate,
    _user: Annotated[DemoUser | None, Depends(require_roles("Officer"))] = None,
):
    try:
        loan = store.create_loan(body.application_id, body.start_date)
    except KeyError:
        raise HTTPException(status_code=404, detail="Application not found")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"loan": loan}


@router.get("/{loan_id}", response_model=LoanResponse)
def get_loan(
    loan_id: str,
    user: Annotated[DemoUser | None, Depends(get_current_user)] = None,
):
    loan = store.get_loan(loan_id)
    if loan is None:
        raise HTTPException(status_code=404, detail="Loan not found")
    assert_borrower_owns_loan(loan, user)
    return {"loan": loan}


@router.post("/{loan_id}/payments", response_model=LoanResponse)
def mark_payment(
    loan_id: str,
    body: PaymentMarkRequest,
    _user: Annotated[DemoUser | None, Depends(require_roles("Officer"))] = None,
):
    loan = store.mark_payment(loan_id, body.payment_id, body.status,
                              actor=body.actor, note=body.note)
    if loan is None:
        raise HTTPException(status_code=404, detail="Loan or payment not found")
    return {"loan": loan}


@router.post("/{loan_id}/notes", response_model=LoanResponse, status_code=201)
def add_note(
    loan_id: str,
    body: NoteRequest,
    _user: Annotated[DemoUser | None, Depends(require_roles("Officer", "Appraiser"))] = None,
):
    loan = store.add_loan_note(loan_id, body.text, body.next_action, body.author)
    if loan is None:
        raise HTTPException(status_code=404, detail="Loan not found")
    return {"loan": loan}


@router.get("/{loan_id}/schedule", response_model=LoanScheduleResponse)
def loan_schedule(loan_id: str):
    """Full grace-aware amortisation schedule for one loan.

    The grace months are interest-only (DBE construction phase); after
    them the loan amortises over the remaining term at the post-grace
    monthly payment. This is the view the loan book should render, so
    grace months show the interest-only amount instead of the post-grace
    payment carried by the stored first-6-months instalment rows.
    """
    schedule = store.loan_schedule(loan_id)
    if schedule is None:
        raise HTTPException(status_code=404, detail="Loan not found")
    return schedule
