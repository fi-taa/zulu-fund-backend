"""Loan products."""

from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException

from .. import store
from ..schemas import LoanProduct, LoanProductCreate, LoanProductUpdate, RulesCheckRequest, RulesCheckResponse

router = APIRouter(prefix="/api/products", tags=["products"])


@router.get("")
def list_products():
    return {"products": store.get_products()}


@router.post("", status_code=201)
def create_product(body: LoanProductCreate):
    if body.id and store.get_product(body.id) is not None:
        raise HTTPException(status_code=409, detail=f"Product {body.id} already exists")
    product = LoanProduct(
        id=body.id or f"PRD-{int(time.time() * 1000)}", name=body.name,
        description=body.description, min_rate_pct=body.min_rate_pct,
        max_rate_pct=body.max_rate_pct, max_ltv_pct=body.max_ltv_pct,
        max_term_years=body.max_term_years, min_monthly_income=body.min_monthly_income,
        max_amount=body.max_amount, active=body.active, sector=body.sector,
        grace_years=body.grace_years, equity_pct=body.equity_pct)
    store.save_product(product)
    return {"product": product}


@router.get("/{product_id}")
def get_product(product_id: str):
    p = store.get_product(product_id)
    if p is None:
        raise HTTPException(status_code=404, detail="Product not found")
    return {"product": p}


@router.patch("/{product_id}")
def update_product(product_id: str, patch: LoanProductUpdate):
    existing = store.get_product(product_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Product not found")
    data = existing.model_dump()
    for k, v in patch.model_dump(exclude_none=True).items():
        data[k] = v
    # Cross-field check the patch schema cannot see: a patch that sets
    # only min_rate_pct above the stored max_rate_pct (or vice versa).
    # Checked here, not left to LoanProduct.model_validate, so the
    # caller gets a 422 instead of an unhandled 500.
    if data["min_rate_pct"] > data["max_rate_pct"]:
        raise HTTPException(status_code=422, detail="min_rate_pct must not exceed max_rate_pct")
    updated = LoanProduct.model_validate(data)
    store.save_product(updated)
    return {"product": updated}


@router.delete("/{product_id}")
def delete_product(product_id: str):
    if not store.delete_product(product_id):
        raise HTTPException(status_code=404, detail="Product not found")
    return {"deleted": product_id}


@router.post("/{product_id}/rules-check", response_model=RulesCheckResponse,
              description="Check a loan case against this product's rules. "
              "The path product is authoritative: if the request body also "
              "carries a product_id it must match the path, otherwise 422.")
def rules_check(product_id: str, body: RulesCheckRequest):
    # Cycle 16: the body product_id used to be silently ignored in
    # favour of the path param — a caller checking the wrong product
    # got the right-looking answer for the wrong product. A mismatch
    # is a 422; a match (or no body product_id) proceeds as before.
    if body.product_id is not None and body.product_id != product_id:
        raise HTTPException(
            status_code=422,
            detail=f"product_id in body ({body.product_id}) does not match "
                   f"path product ({product_id})")
    p = store.get_product(product_id)
    if p is None:
        raise HTTPException(status_code=404, detail="Product not found")
    # Cycle 25: LTV is on the FINANCED principal (loan minus down
    # payment), the same basis the decision warnings, the sizer and
    # loan booking use. Before this the check used the gross loan
    # amount, so a case with a down payment failed here while the
    # warnings path passed it (1,000,000 / 1,200,000 = 83.3% here vs
    # financed 900,000 / 1,200,000 = 75% there).
    financed = max(0.0, body.loan_amount - body.down_payment)
    ltv = financed / body.property_value * 100 if body.property_value else 0
    # Cycle 25: affordability — the fund's max_affordability_pct
    # (seed 50%) used to exist only as a number on the settings page;
    # nothing enforced it. The check prices the same monthly payment
    # the sizer returns for these terms (post-grace, on the financed
    # principal) and compares it with the borrower's income. Zero
    # income can afford nothing, so that check fails with no value.
    payment = store.sizer_calculate(
        financed, body.annual_rate_pct, body.term_years, 0.0,
        body.grace_years)["monthly_payment"]
    afford_cap = store.get_settings().max_affordability_pct
    if body.monthly_income > 0:
        # Like the LTV check, the verdict uses the unrounded figure
        # and the displayed value is rounded to 1dp.
        afford_pct = payment / body.monthly_income * 100
        afford_value: float | None = round(afford_pct, 1)
        afford_passed = afford_pct <= afford_cap
    else:
        afford_value = None
        afford_passed = False
    checks = [
        {"rule": f"LTV <= {p.max_ltv_pct}%", "value": round(ltv, 1), "passed": ltv <= p.max_ltv_pct},
        {"rule": f"Term <= {p.max_term_years} years", "value": body.term_years, "passed": body.term_years <= p.max_term_years},
        {"rule": f"Monthly income >= ETB {p.min_monthly_income:,.0f}", "value": body.monthly_income, "passed": body.monthly_income >= p.min_monthly_income},
        {"rule": f"Amount <= ETB {p.max_amount:,.0f}", "value": body.loan_amount, "passed": body.loan_amount <= p.max_amount},
        {"rule": f"Rate within {p.min_rate_pct}–{p.max_rate_pct}%", "value": body.annual_rate_pct, "passed": p.min_rate_pct <= body.annual_rate_pct <= p.max_rate_pct},
        {"rule": f"Monthly payment <= {afford_cap}% of income", "value": afford_value, "passed": afford_passed},
        {"rule": "Product is active", "value": p.active, "passed": p.active},
    ]
    return {"product_id": product_id, "passed": all(c["passed"] for c in checks), "checks": checks}
