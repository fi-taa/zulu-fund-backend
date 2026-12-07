"""Zulu Fund — FastAPI backend entrypoint.

Run from the ``backend/`` directory:
    uvicorn main:app --reload --port 8000
Docs: http://localhost:8000/docs  |  Health: http://localhost:8000/health
"""

from __future__ import annotations

import os

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from zulufund.routers import (
    applications, appraisals, audit, auth, borrowers, early_warning, loans,
    milestones, misc, payments, products, sizer,
)
from zulufund.security import auth_required, decode_token

app = FastAPI(
    title="Zulu Fund API",
    description=(
        "Lending platform API for Zulu Fund (Zulu Tech PLC). "
        "Demo backend: local SQLite store, password login (OIDC-ready), fictional data only. "
        "Set ZULU_FUND_REQUIRE_AUTH=1 to enforce Bearer tokens. Planned production: PostgreSQL + DBE OIDC."
    ),
    version="0.1.0",
)

# Demo CORS: allow Next.js on common local ports. Tighten origins in production.
frontend_origin = os.environ.get("ZULU_FUND_FRONTEND_ORIGIN", "http://localhost:3000")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        frontend_origin,
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:3001",
        "http://127.0.0.1:3001",
        "http://localhost:3002",
        "http://127.0.0.1:3002",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_AUTH_PUBLIC_API = {"/api/auth/login", "/api/auth/register", "/api/auth/providers", "/api/auth/roles"}


@app.middleware("http")
async def enforce_bearer_when_required(request: Request, call_next):
    """When ZULU_FUND_REQUIRE_AUTH=1, every /api/* call needs a Bearer token
    (except login/providers/roles). Per-route require_roles still applies."""
    if not auth_required():
        return await call_next(request)
    # CORS preflight must pass without a Bearer token; browsers send OPTIONS first.
    if request.method == "OPTIONS":
        return await call_next(request)
    path = request.url.path
    if not path.startswith("/api/") or path in _AUTH_PUBLIC_API:
        return await call_next(request)
    authorization = request.headers.get("authorization") or ""
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return JSONResponse(status_code=401, content={"detail": "Sign in required"})
    try:
        decode_token(token.strip())
    except Exception:
        return JSONResponse(status_code=401, content={"detail": "Invalid or expired session"})
    return await call_next(request)


app.include_router(applications.router)
app.include_router(appraisals.router)
app.include_router(loans.router)
app.include_router(milestones.router)
app.include_router(audit.router)
app.include_router(auth.router)
app.include_router(sizer.router)
app.include_router(products.router)
app.include_router(borrowers.router)
app.include_router(payments.router)
app.include_router(early_warning.router)
app.include_router(misc.router)


@app.get("/health")
def health():
    # Cycle 6: readiness, not just liveness — the demo DB status rides
    # along so the morning check can tell a running-but-unseeded (or
    # unreachable) store from a healthy one. A DB failure is HTTP 503.
    from zulufund import store

    db = store.db_status()
    body = {"status": "ok", "service": "zulu-fund-api", "version": "0.1.0",
            "db": db}
    if db["status"] != "ok":
        body["status"] = "error"
        return JSONResponse(status_code=503, content=body)
    return body


@app.get("/")
def root():
    return {"service": "Zulu Fund API", "docs": "/docs", "health": "/health"}
