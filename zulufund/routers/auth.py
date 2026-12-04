"""Auth — password login now; OIDC/SSO-shaped for DBE later.

Provider ``password`` is the MVP bridge (seeded users, shared demo password).
Provider ``oidc`` is reserved: enable when DBE IdP details land at immersion.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from .. import store
from ..schemas import DemoUser, LoginRequest, LoginResponse, Role
from ..security import (
    DEMO_PASSWORD,
    create_token,
    demo_password_hash,
    get_current_user,
    require_user,
    verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])

DEMO_ROLES: list[Role] = ["Borrower", "Officer", "Appraiser"]


@router.get("/providers")
def providers():
    """SSO-ready catalogue. Frontends should render enabled providers only."""
    return {
        "default": "password",
        "providers": [
            {
                "id": "password",
                "label": "Email and password",
                "enabled": True,
                "demo_hint": f"Seeded users · password `{DEMO_PASSWORD}`",
            },
            {
                "id": "oidc",
                "label": "Sign in with DBE (OIDC)",
                "enabled": False,
                "note": "Wire Azure AD / DBE IdP at immersion — same session shape as password login.",
            },
        ],
    }


@router.post("/login", response_model=LoginResponse)
def login(body: LoginRequest):
    record = store.get_user_record_by_email(body.email.strip().lower())
    if record is None or not record.active:
        raise HTTPException(status_code=401, detail="Unknown email or wrong password")
    password_hash = record.password_hash or demo_password_hash()
    if not verify_password(body.password, password_hash):
        raise HTTPException(status_code=401, detail="Unknown email or wrong password")
    if not record.password_hash:
        store.set_user_password_hash(record.id, password_hash)
    user = DemoUser(
        id=record.id, name=record.name, email=record.email,
        role=record.role, active=record.active,
    )
    return LoginResponse(token=create_token(user), user=user, demo=True, provider="password")


@router.get("/me", response_model=DemoUser)
def me(user: Annotated[DemoUser, Depends(require_user)]):
    live = store.get_user(user.id)
    if live is None or not live.active:
        raise HTTPException(status_code=401, detail="Account inactive or missing")
    return live


@router.post("/logout")
def logout(_user: Annotated[DemoUser | None, Depends(get_current_user)] = None):
    # Bearer tokens are client-held; logout is a no-op server-side until SSO sessions exist.
    return {"ok": True}


@router.get("/roles")
def roles():
    return {"roles": DEMO_ROLES}
