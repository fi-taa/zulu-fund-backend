"""Keep internal validation results out of non-officer responses."""
from fastapi.responses import JSONResponse

from . import store
from .schemas import Application, DemoUser


def can_view_analysis(user: DemoUser | None) -> bool:
    if not user or user.role != "Officer":
        return False
    account = store.get_user(user.id)
    return bool(account and account.active and account.role == "Officer")


def public_application(row: dict) -> dict:
    # Only mutate detached output dictionaries, never the persisted document.
    for doc in row.get("documents", []):
        doc.pop("ai_reason", None)
        if doc.get("stage") == "pending_review":
            doc["stage"] = "submitted"
        elif doc.get("stage") == "ai_failed":
            doc["stage"] = "replacement_required"
    return row


def application_response(app: Application, user: DemoUser | None, status=200):
    row = app.model_dump(mode="json")
    if not can_view_analysis(user):
        public_application(row)
    return JSONResponse({"application": row}, status_code=status, headers={"Cache-Control": "private, no-store"})


def visible_events(entries, user):
    if can_view_analysis(user):
        return entries
    # Older document entries may contain model text even in approval notes.
    return [entry for entry in entries if not entry.action.startswith("Document ")]
