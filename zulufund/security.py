"""Password hashing + signed Bearer tokens (stdlib only).

Demo password for every seeded user: ``demo-pass``.
Set ``ZULU_FUND_REQUIRE_AUTH=1`` to reject unauthenticated API calls.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from typing import Annotated

from fastapi import Depends, Header, HTTPException

from .schemas import DemoUser, Role

DEMO_PASSWORD = "demo-pass"
# Fixed salt so seed hashes are stable across restarts / re-seeds.
_DEMO_SALT = bytes.fromhex("7a756c7566756e643230323664656d6f")  # zulufund2026demo
_TOKEN_TTL_SEC = 60 * 60 * 24 * 7  # 7 days


def _secret() -> bytes:
    return os.environ.get("ZULU_FUND_AUTH_SECRET", "zulu-fund-mvp-dev-secret").encode()


def hash_password(password: str, *, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 120_000)
    return f"pbkdf2${salt.hex()}${digest.hex()}"


def demo_password_hash() -> str:
    return hash_password(DEMO_PASSWORD, salt=_DEMO_SALT)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        kind, salt_hex, digest_hex = password_hash.split("$", 2)
    except ValueError:
        return False
    if kind != "pbkdf2":
        return False
    salt = bytes.fromhex(salt_hex)
    expected = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 120_000)
    return hmac.compare_digest(expected.hex(), digest_hex)


def create_token(user: DemoUser) -> str:
    payload = {
        "sub": user.id,
        "email": user.email,
        "role": user.role,
        "name": user.name,
        "exp": int(time.time()) + _TOKEN_TTL_SEC,
    }
    body = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")
    sig = hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def decode_token(token: str) -> DemoUser:
    try:
        body, sig = token.split(".", 1)
    except ValueError as e:
        raise HTTPException(status_code=401, detail="Invalid token") from e
    expected = hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, sig):
        raise HTTPException(status_code=401, detail="Invalid token")
    pad = "=" * (-len(body) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(body + pad))
    except (json.JSONDecodeError, ValueError) as e:
        raise HTTPException(status_code=401, detail="Invalid token") from e
    if int(payload.get("exp", 0)) < int(time.time()):
        raise HTTPException(status_code=401, detail="Token expired")
    return DemoUser(
        id=str(payload["sub"]),
        email=str(payload["email"]),
        name=str(payload.get("name") or payload["email"]),
        role=payload["role"] if payload.get("role") in ("Borrower", "Officer", "Appraiser") else "Officer",
        active=True,
    )


def auth_required() -> bool:
    return os.environ.get("ZULU_FUND_REQUIRE_AUTH", "0") == "1"


def get_current_user(
    authorization: Annotated[str | None, Header()] = None,
) -> DemoUser | None:
    """Return the signed-in user, or None when auth is optional and no token was sent."""
    if not authorization:
        if auth_required():
            raise HTTPException(status_code=401, detail="Sign in required")
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status_code=401, detail="Expected Bearer token")
    return decode_token(token)


def require_user(user: Annotated[DemoUser | None, Depends(get_current_user)]) -> DemoUser:
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in required")
    return user


def actor_name(user: DemoUser | None, fallback: str = "Officer") -> str:
    return user.name if user else fallback


def require_roles(*roles: Role):
    """Enforce role when a user is present. With auth off and no token,
    demo stays open (returns None). With auth on, missing token → 401."""

    def _dep(user: Annotated[DemoUser | None, Depends(get_current_user)]) -> DemoUser | None:
        if user is None:
            if auth_required():
                raise HTTPException(status_code=401, detail="Sign in required")
            return None
        if user.role not in roles:
            raise HTTPException(status_code=403, detail=f"Needs one of: {', '.join(roles)}")
        return user

    return _dep
