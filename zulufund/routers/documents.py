"""Per-attachment validation and revision-bound officer sign-off."""
from datetime import datetime, timezone
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from .. import document_ai as ai, store
from ..schemas import Application, ApplicationResponse, AuditEntry, DemoUser, DocumentReview
from ..security import require_user
from ..document_visibility import application_response

router = APIRouter(prefix="/{app_id}/documents/{doc_id}")


def active_user(session: Annotated[DemoUser, Depends(require_user)]):
    user = store.get_user(session.id)
    if not user or not user.active or user.role != session.role or user.role not in ("Officer", "Borrower"):
        raise HTTPException(403, "An active officer or borrower account is required.")
    return user


User = Annotated[DemoUser, Depends(active_user)]


def locate(conn, app_id, doc_id, user, writing=True):
    app = store._get(conn, "applications", Application, app_id)
    if not app:
        raise HTTPException(404, "Application not found.")
    if user.role == "Borrower" and user.id != app.document_owner:
        raise HTTPException(403, "Contact the assigned officer to attach this document.")
    doc = next((d for d in app.documents if d.id == doc_id), None)
    if not doc:
        raise HTTPException(404, "Document not found.")
    if writing and (app.decision or doc.complete):
        raise HTTPException(409, "This file is locked.")
    return app, doc


def persist(conn, app, doc, user):
    app.status = "Ready to decide" if all(d.complete or not d.required for d in app.documents) else "Missing docs"
    event = AuditEntry(id=f"AUD-{uuid4().hex}", created_at=store._today(), actor=user.name,
                       entity_type="application", entity_id=app.id,
                       action=f"Document {doc.id}: {doc.stage}", note=doc.review_note or doc.ai_reason,
                       details=f"revision={doc.revision} user={user.id}")
    conn.execute("INSERT INTO audit_log VALUES (?,?)", (event.id, event.model_dump_json()))
    store._save(conn, "applications", app)
    return application_response(store._with_warnings(conn, app), user)


def validate_upload(app_id, doc_id, user, data, mime, revision):
    with store._LOCK, store._connect() as conn:
        _, doc = locate(conn, app_id, doc_id, user)
        if revision != (doc.revision or ""):
            raise HTTPException(409, "Document changed. Refresh before uploading.")
    ai.check_file(data, mime)
    try:
        result = ai.validate(data, mime, doc.label)
    except HTTPException as exc:
        if user.role != "Officer":
            raise HTTPException(exc.status_code, "Document processing is unavailable. Try again later.") from None
        raise
    with store._LOCK, store._connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        app, current = locate(conn, app_id, doc_id, user)
        if current.revision != doc.revision or current.label != doc.label:
            raise HTTPException(409, "Document changed during validation. Refresh and try again.")
        current.revision = uuid4().hex
        current.media_type = mime
        current.stage = "pending_review" if result.passed else "ai_failed"
        current.ai_reason = result.reason
        current.validation_mode = result.validation_mode
        current.validation_notice = ai.DEMO_NOTICE if result.validation_mode == "synthetic_demo" else ""
        current.reviewed_at = current.reviewed_by = None
        current.review_note = ""
        conn.execute("INSERT OR REPLACE INTO attachments VALUES (?,?,?,?)",
                     (app_id, doc_id, current.revision, data))
        return persist(conn, app, current, user)


@router.put("/attachment", response_model=ApplicationResponse)
async def upload(app_id: str, doc_id: str, request: Request, user: User, revision: str = ""):
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > ai.LIMIT:
            raise HTTPException(413, "Maximum attachment size is 8 MiB.")
        data.extend(chunk)
    return await run_in_threadpool(validate_upload, app_id, doc_id, user, bytes(data),
                                   request.headers.get("content-type"), revision)


@router.get("/attachment")
def download(app_id: str, doc_id: str, revision: str, user: User):
    with store._LOCK, store._connect() as conn:
        _, doc = locate(conn, app_id, doc_id, user, writing=False)
        row = conn.execute("SELECT content FROM attachments WHERE app_id=? AND doc_id=? AND revision=?",
                           (app_id, doc_id, revision)).fetchone()
        if not row or revision != doc.revision:
            raise HTTPException(404, "Attachment unavailable. Refresh this file.")
        return Response(row[0], media_type=doc.media_type, headers={
            "Content-Disposition": f'attachment; filename="{doc_id}.{ai.TYPES[doc.media_type]}"',
            "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.post("/review", response_model=ApplicationResponse)
def review(app_id: str, doc_id: str, body: DocumentReview, user: User):
    if user.role != "Officer":
        raise HTTPException(403, "Only officers can review documents.")
    if body.decision == "reject" and not body.note.strip():
        raise HTTPException(422, "Explain what needs correcting.")
    with store._LOCK, store._connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        app, doc = locate(conn, app_id, doc_id, user)
        if doc.stage != "pending_review" or body.revision != doc.revision or not conn.execute(
                "SELECT 1 FROM attachments WHERE app_id=? AND doc_id=? AND revision=?",
                (app_id, doc_id, body.revision)).fetchone():
            raise HTTPException(409, "Review requires the current AI-passed attachment.")
        doc.complete = body.decision == "approve"
        doc.stage = "approved" if doc.complete else "rejected"
        doc.reviewed_by = user.name
        doc.reviewed_at = datetime.now(timezone.utc).isoformat()
        doc.review_note = body.note.strip()
        return persist(conn, app, doc, user)
