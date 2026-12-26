"""Applications + decisions router."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from fastapi.responses import JSONResponse
from .. import store
from ..document_visibility import application_response, can_view_analysis, public_application
from .documents import router as documents_router
from ..access import assert_borrower_owns_application, scope_applications
from ..schemas import (
    ApplicationCreate,
    ApplicationResponse,
    ApplicationUpdate,
    DecisionRequest,
    DemoUser,
    NoteRequest,
)
from ..security import get_current_user, require_roles

router = APIRouter(prefix="/api/applications", tags=["applications"])


router.include_router(documents_router)


@router.get("")
def list_applications(user: Annotated[DemoUser | None, Depends(get_current_user)] = None):
    # Lite JSON (no response_model re-validation) — keeps 10k+ lists fast.
    rows = scope_applications(store.list_applications_lite(), user)
    if not can_view_analysis(user):
        for row in rows:
            public_application(row)
    return JSONResponse({"applications": rows}, headers={"Cache-Control": "private, no-store"})


@router.post("", response_model=ApplicationResponse, status_code=201)
def create_application(
    body: ApplicationCreate,
    _user: Annotated[DemoUser | None, Depends(require_roles("Officer", "Borrower"))] = None,
):
    # A linked product must exist; a dangling product_id must never be
    # stored (Cycle 12). Mirrors the PATCH appraisal_id check below.
    if body.product_id is not None:
        if not body.product_id.strip():
            raise HTTPException(status_code=422, detail="product_id must not be empty")
        if store.get_product(body.product_id) is None:
            raise HTTPException(status_code=422, detail=f"Product {body.product_id} not found")
    # Cycle 21 (live sweep): equity above the amount requested is
    # nonsense — the frontend's own validation says "otherwise there
    # is nothing to borrow" — and it used to sail through create,
    # only to book a zero-principal loan later (see the booking guard
    # in store.create_loan). Reject it at the input, where it belongs.
    if body.down_payment > body.requested_amount:
        raise HTTPException(
            status_code=422,
            detail="down_payment must not exceed requested_amount")
    data = body.model_dump()
    if _user and _user.role == "Borrower":
        data["document_owner"] = _user.id
        data["applicant_name"] = _user.name
    elif body.email:
        owner = store.get_user_record_by_email(body.email.strip().lower())
        if owner and owner.role == "Borrower" and owner.name == body.applicant_name:
            data["document_owner"] = owner.id
    app = store.create_application(data)
    return application_response(app, _user, 201)


@router.delete("/{app_id}")
def delete_application(
    app_id: str,
    _user: Annotated[DemoUser | None, Depends(require_roles("Officer"))] = None,
):
    existing = store.get_application(app_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Application not found")
    if not store.delete_application(app_id):
        raise HTTPException(status_code=404, detail="Application not found")
    store.log_audit("Officer", "Application deleted", "application", app_id,
                    f"{existing.applicant_name} — ETB {existing.requested_amount:,.0f} requested.")
    return {"deleted": app_id}


@router.post("/{app_id}/submit", response_model=ApplicationResponse)
def submit_application(app_id: str, user: Annotated[DemoUser | None, Depends(get_current_user)]):
    app = store.submit_application(app_id)
    if app is None:
        raise HTTPException(status_code=404, detail="Application not found")
    return application_response(app, user)


@router.get("/{app_id}/history")
def application_history(app_id: str):
    events = store.application_history(app_id)
    if not events:
        raise HTTPException(status_code=404, detail="Application not found")
    return {"history": events}


@router.get("/{app_id}", response_model=ApplicationResponse)
def get_application(
    app_id: str,
    user: Annotated[DemoUser | None, Depends(get_current_user)] = None,
):
    app = store.get_application(app_id)
    if app is None:
        raise HTTPException(status_code=404, detail="Application not found")
    assert_borrower_owns_application(app, user)
    return application_response(app, user)


@router.patch("/{app_id}", response_model=ApplicationResponse)
def update_application(
    app_id: str,
    patch: ApplicationUpdate,
    user: Annotated[DemoUser | None, Depends(require_roles("Officer", "Borrower"))] = None,
):
    existing = store.get_application(app_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Application not found")
    assert_borrower_owns_application(existing, user)
    if existing.decision is not None:
        # Financial terms are the basis of the recorded decision; changing
        # them afterwards would silently invalidate it.
        raise HTTPException(status_code=409, detail="Application already decided: terms cannot change")
    # exclude_unset (not exclude_none): an explicit null clears the
    # appraisal link, while an omitted field leaves it alone.
    data = patch.model_dump(exclude_unset=True)
    actor = data.pop("actor", "Officer")
    # Cycle 21 (live sweep): status is derived — submit and the
    # decision set it from the documents and the recorded outcome —
    # so NO direct PATCH may set it, not just "Decided". A PATCH to
    # "Ready to decide" with incomplete documents used to succeed
    # with 200 and leave the stored status contradicting the
    # documents. The frontend never sends status (its edit form has
    # no status field; api.ts only forwards it if a caller passes
    # one), so rejecting it breaks no live caller.
    if "status" in data:
        raise HTTPException(
            status_code=400,
            detail="status is derived from documents, submission and "
                   "decision — it cannot be set directly")
    # Cross-field check the partial schema cannot see (Cycle 21, live
    # sweep): a PATCH that raises the down payment above the requested
    # amount — whether by changing the down payment, lowering the
    # request, or both in one call — must 422, like create does.
    # Checked against the MERGED values, not just the patch fields.
    # An explicit null is "not set" (the store skips nulls for these
    # fields), so it falls back to the stored value; a 0 is a real
    # value and must not be treated as unset.
    merged_requested = (data["requested_amount"]
                        if data.get("requested_amount") is not None
                        else existing.requested_amount)
    merged_down = (data["down_payment"]
                   if data.get("down_payment") is not None
                   else existing.down_payment)
    if merged_down > merged_requested:
        raise HTTPException(
            status_code=422,
            detail="down_payment must not exceed requested_amount")
    if "appraisal_id" in data and data["appraisal_id"] is not None:
        appraisal_id = data["appraisal_id"]
        if not appraisal_id.strip():
            raise HTTPException(status_code=422, detail="appraisal_id must not be empty")
        appraisal = store.get_appraisal(appraisal_id)
        if appraisal is None:
            raise HTTPException(status_code=422, detail=f"Appraisal {appraisal_id} not found")
        if appraisal.application_id != app_id:
            raise HTTPException(
                status_code=422,
                detail=f"Appraisal {appraisal_id} belongs to application "
                       f"{appraisal.application_id}, not {app_id}")
    if "product_id" in data and data["product_id"] is not None:
        # Explicit null unlinks (handled by the store); a non-null id
        # must name a product that exists.
        product_id = data["product_id"]
        if not product_id.strip():
            raise HTTPException(status_code=422, detail="product_id must not be empty")
        if store.get_product(product_id) is None:
            raise HTTPException(status_code=422, detail=f"Product {product_id} not found")
    app = store.update_application(app_id, data, actor=actor)
    if app is None:
        raise HTTPException(status_code=404, detail="Application not found")
    return application_response(app, user)


@router.post("/{app_id}/decision", response_model=ApplicationResponse, status_code=201)
def make_decision(
    app_id: str,
    body: DecisionRequest,
    _user: Annotated[DemoUser | None, Depends(require_roles("Officer"))] = None,
):
    try:
        app = store.save_decision(app_id, body.outcome, body.note, body.decided_by)
    except KeyError:
        raise HTTPException(status_code=404, detail="Application not found")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except store.DecisionBlocked as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return application_response(app, _user, 201)


@router.post("/{app_id}/documents")
def retired_checkbox(app_id: str):
    raise HTTPException(409, "Attach the document for AI validation and officer review.")


@router.post("/{app_id}/notes", response_model=ApplicationResponse, status_code=201)
def add_note(app_id: str, body: NoteRequest, user: Annotated[DemoUser | None, Depends(get_current_user)]):
    app = store.add_application_note(app_id, body.text, body.next_action, body.author)
    if app is None:
        raise HTTPException(status_code=404, detail="Application not found")
    return application_response(app, user, 201)
