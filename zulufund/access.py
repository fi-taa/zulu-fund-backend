"""Role helpers for list scoping + route guards."""

from __future__ import annotations

from fastapi import HTTPException

from .schemas import DemoUser


def scope_applications(rows: list[dict], user: DemoUser | None) -> list[dict]:
    if user is None or user.role != "Borrower":
        return rows
    return [r for r in rows if r.get("applicant_name") == user.name]


def scope_loans(rows: list[dict], user: DemoUser | None) -> list[dict]:
    if user is None or user.role != "Borrower":
        return rows
    return [r for r in rows if r.get("borrower_name") == user.name]


def assert_borrower_owns_application(app: object, user: DemoUser | None) -> None:
    if user is None or user.role != "Borrower":
        return
    name = getattr(app, "applicant_name", None)
    if name != user.name:
        raise HTTPException(status_code=403, detail="Not your application")


def assert_borrower_owns_loan(loan: object, user: DemoUser | None) -> None:
    if user is None or user.role != "Borrower":
        return
    name = getattr(loan, "borrower_name", None)
    if name != user.name:
        raise HTTPException(status_code=403, detail="Not your loan")
