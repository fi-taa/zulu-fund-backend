"""Auth — password login now; OIDC/SSO-shaped for DBE later.

Provider ``password`` is the MVP bridge (seeded users, shared demo password).
Provider ``oidc`` is reserved: enable when DBE IdP details land at immersion.
"""

from __future__ import annotations

import re
import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from .. import store
from ..schemas import DemoUser, LoginRequest, LoginResponse, RegisterRequest, Role, UserRecord
from ..security import (
    DEMO_PASSWORD,
    create_token,
    demo_password_hash,
    get_current_user,
    hash_password,
    require_user,
    verify_password,
)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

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


def _session(user: DemoUser) -> LoginResponse:
    return LoginResponse(token=create_token(user), user=user, demo=True, provider="password")


@router.post("/register", response_model=LoginResponse)
def register(body: RegisterRequest):
    """Self-serve borrower account. Officers and appraisers stay provisioned."""
    email = body.email.strip().lower()
    name = " ".join(body.name.split())
    if len(name) < 2:
        raise HTTPException(status_code=422, detail="Enter your full name")
    if not _EMAIL_RE.match(email):
        raise HTTPException(status_code=422, detail="Enter a valid email address")
    if store.get_user_record_by_email(email) is not None:
        raise HTTPException(status_code=409, detail="An account with this email already exists")
    user_id = f"USR-{secrets.token_hex(4).upper()}"
    record = UserRecord(
        id=user_id,
        name=name,
        email=email,
        role="Borrower",
        active=True,
        password_hash=hash_password(body.password),
    )
    store.save_user(record)
    user = DemoUser(id=record.id, name=record.name, email=record.email, role=record.role, active=True)
    return _session(user)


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
    return _session(user)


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
