"""Zulu Fund — data layer (demo).

Backed for tonight's demo by a local SQLite file (default
``backend/zulu_fund_demo.db``; set ``ZULU_FUND_DB=:memory:`` for an
in-memory store, or a path for a file store). The public functions in
this module — ``get_applications``, ``save_decision``, ``mark_payment``,
… — are the interface the routers call. Swapping to PostgreSQL later
means replacing this module's internals (SQLAlchemy + a ``DATABASE_URL``)
without changing the routers or the API shape: the same function names
and the same Pydantic schemas in ``schemas.py`` stay in place.

Nested lists (documents, notes, comparables, payments) are stored as
JSON text columns in the demo; in PostgreSQL they become JSONB columns
or normalised tables.

NOT production: no auth, demo data only. The audit trail in this
module is append-only demo logging, not a production audit system.
"""

from __future__ import annotations

import datetime
import json
import os
import sqlite3
import threading
from pathlib import Path

from .schemas import (
    Appraisal,
    Application,
    AuditEntry,
    Decision,
    DisbursementMilestone,
    FollowUp,
    FollowUpNote,
    FundSettings,
    Loan,
    Payment,
)
from .seed import (
    SEED_ALERTS, SEED_APPRAISALS, SEED_APPLICATIONS, SEED_AUDIT,
    SEED_BORROWERS, SEED_FOLLOWUPS, SEED_LOANS, SEED_MILESTONES,
    SEED_NOTIFICATIONS, SEED_PRODUCTS, SEED_REPORTS, SEED_SCENARIOS,
    SEED_SETTINGS, SEED_USERS,
)

# RLock (not Lock): audit logging and lookups happen inside already-locked
# store functions (e.g. save_decision -> log_audit), so the lock must be
# re-entrant or the process deadlocks.
_LOCK = threading.RLock()


def db_path() -> str:
    """Resolve the SQLite location. ``:memory:`` keeps everything in RAM."""
    return os.environ.get("ZULU_FUND_DB") or str(
        Path(__file__).resolve().parent.parent / "zulu_fund_demo.db"
    )


def db_status() -> dict:
    """Readiness probe for the demo store (Cycle 6): a cheap round-trip
    that proves the SQLite database is reachable and seeded. Returns
    ``{"status": "ok", "mode": "memory"|"file", ...}`` or
    ``{"status": "error", "error": ...}`` — the /health endpoint maps
    the error case to HTTP 503. ``mode`` tells the morning check which
    store is live: ``:memory:`` re-seeds on every restart, a file
    persists across restarts."""
    path = db_path()
    mode = "memory" if path == ":memory:" else "file"
    try:
        with _LOCK, _connect() as conn:
            _init(conn)
            count = conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0]
        info: dict = {"status": "ok", "mode": mode, "applications": count}
        if mode == "file":
            info["path"] = path
        return info
    except Exception as exc:  # noqa: BLE001 — readiness must report, not raise
        return {"status": "error", "mode": mode, "error": str(exc)}


_MEM_CONN: sqlite3.Connection | None = None


def _connect() -> sqlite3.Connection:
    # :memory: must share one connection or every request would see a fresh,
    # empty database. File databases get a fresh connection per call.
    global _MEM_CONN
    if db_path() == ":memory:":
        if _MEM_CONN is None:
            _MEM_CONN = sqlite3.connect(":memory:", check_same_thread=False)
            _MEM_CONN.row_factory = sqlite3.Row
        return _MEM_CONN
    conn = sqlite3.connect(db_path(), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def _init(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS attachments (
            app_id TEXT, doc_id TEXT, revision TEXT NOT NULL, content BLOB NOT NULL,
            PRIMARY KEY(app_id, doc_id));
        CREATE TABLE IF NOT EXISTS applications (id TEXT PRIMARY KEY, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS appraisals   (id TEXT PRIMARY KEY, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS loans        (id TEXT PRIMARY KEY, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS products     (id TEXT PRIMARY KEY, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS borrowers    (id TEXT PRIMARY KEY, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS scenarios    (id TEXT PRIMARY KEY, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS alerts       (id TEXT PRIMARY KEY, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS notifications (id TEXT PRIMARY KEY, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS followups    (id TEXT PRIMARY KEY, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS users        (id TEXT PRIMARY KEY, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS reports      (id TEXT PRIMARY KEY, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS settings     (id TEXT PRIMARY KEY, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS audit_log    (id TEXT PRIMARY KEY, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS milestones   (id TEXT PRIMARY KEY, data TEXT NOT NULL);
        """
    )
    if conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0] == 0:
        for app in SEED_APPLICATIONS:
            conn.execute("INSERT INTO applications VALUES (?, ?)",
                         (app.id, app.model_dump_json()))
        for apr in SEED_APPRAISALS:
            conn.execute("INSERT INTO appraisals VALUES (?, ?)",
                         (apr.id, apr.model_dump_json()))
        for loan in SEED_LOANS:
            conn.execute("INSERT INTO loans VALUES (?, ?)",
                         (loan.id, loan.model_dump_json()))
    for table, items in [
        ("products", SEED_PRODUCTS), ("borrowers", SEED_BORROWERS),
        ("scenarios", SEED_SCENARIOS), ("alerts", SEED_ALERTS),
        ("notifications", SEED_NOTIFICATIONS), ("followups", SEED_FOLLOWUPS),
        ("users", SEED_USERS), ("reports", SEED_REPORTS),
        ("audit_log", SEED_AUDIT), ("milestones", SEED_MILESTONES),
    ]:
        if conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0:
            for item in items:
                conn.execute(f"INSERT INTO {table} VALUES (?, ?)", (item.id, item.model_dump_json()))
    if conn.execute("SELECT COUNT(*) FROM settings").fetchone()[0] == 0:
        conn.execute("INSERT INTO settings VALUES (?, ?)", ("default", SEED_SETTINGS.model_dump_json()))
    _maybe_scale_seed(conn)
    # Old checkbox ticks have no evidence. Preserve closed history only.
    if conn.execute("PRAGMA user_version").fetchone()[0] == 0:
        for app in _all(conn, "applications", Application):
            if not app.decision and any(d.complete and not d.revision for d in app.documents):
                for d in app.documents:
                    if not d.revision:
                        d.complete = False
                if app.status == "Ready to decide":
                    app.status = "Missing docs"
                conn.execute("UPDATE applications SET data=? WHERE id=?", (app.model_dump_json(), app.id))
        conn.execute("PRAGMA user_version=1")
    conn.commit()


def _maybe_scale_seed(conn: sqlite3.Connection) -> None:
    """Append bulk fictional rows when ZULU_FUND_SCALE_SEED > 0 (once per DB)."""
    raw = os.environ.get("ZULU_FUND_SCALE_SEED", "0").strip() or "0"
    try:
        n = int(raw)
    except ValueError:
        n = 0
    if n <= 0:
        return
    # Marker row: first scale application id.
    if conn.execute("SELECT 1 FROM applications WHERE id = 'ZT-2000'").fetchone():
        return
    from .scale_seed import generate_scale
    apps, aprs, loans, borrowers, alerts = generate_scale(n)
    conn.executemany(
        "INSERT INTO applications VALUES (?, ?)",
        [(a.id, a.model_dump_json()) for a in apps],
    )
    conn.executemany(
        "INSERT INTO appraisals VALUES (?, ?)",
        [(a.id, a.model_dump_json()) for a in aprs],
    )
    conn.executemany(
        "INSERT INTO loans VALUES (?, ?)",
        [(a.id, a.model_dump_json()) for a in loans],
    )
    conn.executemany(
        "INSERT INTO borrowers VALUES (?, ?)",
        [(a.id, a.model_dump_json()) for a in borrowers],
    )
    conn.executemany(
        "INSERT INTO alerts VALUES (?, ?)",
        [(a.id, a.model_dump_json()) for a in alerts],
    )


def _today() -> str:
    return datetime.date.today().isoformat()


def _next_num(items, prefix: str, start: int) -> int:
    """Next numeric suffix for ids like ``ZT-1007`` / ``LN-2005``.

    Tolerant of ids that do not follow the pattern (they are skipped
    instead of raising IndexError on ``split("-")[1]``).
    """
    nums = []
    for item in items:
        parts = item.id.split("-")
        if len(parts) == 2 and parts[0] == prefix and parts[1].isdigit():
            nums.append(int(parts[1]))
    return max(nums) + 1 if nums else start


# ---------------------------------------------------------------------------
# Audit trail (append-only)
# ---------------------------------------------------------------------------

def log_audit(actor: str, action: str, entity_type: str, entity_id: str,
              note: str = "", details: str = "") -> AuditEntry:
    """Append one audit entry. Never updates or deletes existing entries."""
    import uuid
    entry = AuditEntry(
        id=f"AUD-{uuid.uuid4().hex[:12]}", created_at=_today(), actor=actor,
        action=action, entity_type=entity_type, entity_id=entity_id,
        note=note, details=details)
    with _LOCK, _connect() as conn:
        _init(conn)
        _save(conn, "audit_log", entry)
    return entry


def _audit_with_seq() -> list[tuple[int, AuditEntry]]:
    """All audit rows with their insertion sequence (Cycle 27).

    ``AuditEntry`` carries only a date (``created_at``), and the ids
    are random uuids, so neither field orders same-day entries:
    sorting by date alone left same-day entries in uuid order, which
    is effectively random and differs on every fresh database. The
    table itself keeps the order, though: it is a plain SQLite table
    (no WITHOUT ROWID), append-only — nothing ever updates or deletes
    an audit row — so ``rowid`` is a faithful insertion sequence
    (seed rows 1..5 in SEED_AUDIT order, later rows 6, 7, ...). No
    schema change, no new field on the entry, no API change: the
    sequence is an internal sort key only, read here and dropped
    before anything leaves the store.
    """
    with _LOCK, _connect() as conn:
        _init(conn)
        rows = conn.execute(
            "SELECT rowid AS seq, data FROM audit_log ORDER BY seq").fetchall()
        return [(r["seq"], AuditEntry.model_validate_json(r["data"]))
                for r in rows]


def list_audit(entity_type: str | None = None, entity_id: str | None = None,
               action: str | None = None, limit: int = 100) -> list[AuditEntry]:
    pairs = _audit_with_seq()
    if entity_type:
        pairs = [p for p in pairs if p[1].entity_type == entity_type]
    if entity_id:
        pairs = [p for p in pairs if p[1].entity_id == entity_id]
    if action:
        pairs = [p for p in pairs if p[1].action == action]
    # Newest first. created_at is a date, so same-day entries tie —
    # the tiebreak is the insertion sequence (rowid), newest first:
    # without it the order was the random uuid order of the ids.
    pairs.sort(key=lambda p: (p[1].created_at, p[0]), reverse=True)
    return [e for _, e in pairs[:max(1, limit)]]


def application_audit_entries(app_id: str) -> list[AuditEntry]:
    """The audit trail for one application, newest first (Cycle 27).

    The application's own entries plus its appraisal events (the
    Cycle 23 merge), ordered by the same (date, insertion sequence)
    key as list_audit. Merging two already-sorted lists and sorting
    by date alone would NOT do this: entries and appraisal events
    interleaved in time would come out grouped by source instead of
    in event order, so the merge happens here on the shared sequence.
    """
    pairs = _audit_with_seq()
    appraisal_ids = {a.id for a in get_appraisals()
                     if a.application_id == app_id}
    merged = [p for p in pairs
              if (p[1].entity_type == "application" and p[1].entity_id == app_id)
              or (p[1].entity_type == "appraisal"
                  and p[1].entity_id in appraisal_ids)]
    merged.sort(key=lambda p: (p[1].created_at, p[0]), reverse=True)
    return [e for _, e in merged]


def loan_audit_entries(loan_id: str) -> list[AuditEntry]:
    """The audit trail for one loan, newest first (Cycle 27).

    The loan's own entries plus the payment and milestone events that
    carry it in details — merged on the shared insertion sequence,
    like application_audit_entries, so same-day events interleave in
    true event order instead of grouping by source.
    """
    pairs = _audit_with_seq()
    merged = [p for p in pairs
              if (p[1].entity_type == "loan" and p[1].entity_id == loan_id)
              or (p[1].entity_type in ("payment", "milestone")
                  and f"loan_id={loan_id}" in p[1].details)]
    merged.sort(key=lambda p: (p[1].created_at, p[0]), reverse=True)
    return [e for _, e in merged]


def get_audit(entry_id: str) -> AuditEntry | None:
    return _one("audit_log", AuditEntry, entry_id)


def _create_notification(conn: sqlite3.Connection, title: str, body: str,
                         href: str) -> "NotificationItem":
    """Append one unread notification (Cycle 24).

    Decisions, bookings and missed payments used to happen silently —
    the notifications list only ever held its four seed rows (the gap
    Cycle 9 noted). Every such event now tells the officer, in the
    same shape as the seed rows: an NT-nn id, title, body, today's
    date, unread, and the page the event belongs to. Callers decide
    WHEN to notify (e.g. only on the transition INTO Missed, never on
    a re-mark or a Paid); this helper only writes the row.
    ``NotificationItem`` is imported below (late import, like the
    other expansion models) but resolved at call time, so this works
    from the earlier-defined mutation functions.
    """
    existing = _all(conn, "notifications", NotificationItem)
    note = NotificationItem(
        id=f"NT-{_next_num(existing, 'NT', 1):02d}",
        title=title, body=body, created_at=_today(), read=False, href=href)
    _save(conn, "notifications", note)
    return note


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------

def _all(conn: sqlite3.Connection, table: str, model):
    rows = conn.execute(f"SELECT data FROM {table} ORDER BY id").fetchall()
    return [model.model_validate_json(r["data"]) for r in rows]


def _all_raw(conn: sqlite3.Connection, table: str) -> list[dict]:
    """JSON rows without Pydantic — list endpoints stay fast at 10k+."""
    rows = conn.execute(f"SELECT data FROM {table} ORDER BY id").fetchall()
    return [json.loads(r["data"]) for r in rows]


def _get(conn: sqlite3.Connection, table: str, model, item_id: str):
    row = conn.execute(f"SELECT data FROM {table} WHERE id = ?", (item_id,)).fetchone()
    return model.model_validate_json(row["data"]) if row else None


def _save(conn: sqlite3.Connection, table: str, item) -> None:
    conn.execute(
        f"INSERT INTO {table} (id, data) VALUES (?, ?) "
        f"ON CONFLICT(id) DO UPDATE SET data = excluded.data",
        (item.id, item.model_dump_json()),
    )
    conn.commit()


# ---------------------------------------------------------------------------
# Applications
# ---------------------------------------------------------------------------

def _grouped_number(value: float) -> str:
    """Format an ETB figure with thousands separators: 800,000, not 800000."""
    return f"{value:,.0f}" if float(value) == int(value) else f"{value:,.15g}"


def _fund_ltv_cap(conn: sqlite3.Connection) -> float:
    """The fund-wide LTV cap from settings (seed 80%).

    The fallback cap for applications with no product link (Cycle 12):
    a linked application reads its cap from the product instead, and
    only an unlinked one (or one whose product was deleted) uses this.
    It mirrors the project product's max_ltv_pct (80%).
    """
    row = conn.execute("SELECT data FROM settings WHERE id = 'default'").fetchone()
    if row is None:
        return FundSettings().max_ltv_pct
    return FundSettings.model_validate_json(row["data"]).max_ltv_pct


def _fund_affordability_cap(conn: sqlite3.Connection) -> float:
    """The fund-wide affordability cap from settings (seed 50%).

    The cap the decision warnings and the product rules-check both
    enforce (Cycle 25): the monthly payment must not exceed this
    share of the borrower's monthly income. Before Cycle 25 the
    setting existed but nothing read it.
    """
    row = conn.execute("SELECT data FROM settings WHERE id = 'default'").fetchone()
    if row is None:
        return FundSettings().max_affordability_pct
    return FundSettings.model_validate_json(row["data"]).max_affordability_pct


def _application_ltv_cap(conn: sqlite3.Connection, app: Application) -> float:
    """The LTV cap for one application (Cycle 12).

    The linked product's max_ltv_pct when a product is linked,
    otherwise the fund-wide cap in settings. A linked product that
    has since been deactivated still supplies its cap — the link was
    made while it was active, and the terms the application was
    assessed under do not change because the product later closed
    to new business. A dangling link (product deleted) falls back
    to the fund cap rather than failing the read.
    """
    if app.product_id:
        product = _get(conn, "products", LoanProduct, app.product_id)
        if product is not None:
            return product.max_ltv_pct
    return _fund_ltv_cap(conn)


def compute_application_warnings(conn: sqlite3.Connection, app: Application) -> list[str]:
    """Decision warnings for one application (Cycle 10).

    Computed on read from the linked appraisal and the LTV cap.
    WARN, not block: nothing here changes whether an approval or a
    booking succeeds — it only surfaces the risk for the officer.
    No warning without a linked appraisal, or while the appraisal is
    not Done. Cycle 12: the cap is the linked product's max_ltv_pct
    when a product is linked, otherwise the fund-wide cap in settings.
    """
    if not app.appraisal_id:
        return []
    appraisal = _get(conn, "appraisals", Appraisal, app.appraisal_id)
    if appraisal is None or appraisal.status != "Done":
        return []
    warnings: list[str] = []
    if appraisal.estimated_value < app.requested_amount:
        warnings.append(
            f"Appraised value (ETB {_grouped_number(appraisal.estimated_value)}) "
            f"is below the requested amount (ETB {_grouped_number(app.requested_amount)})")
    if appraisal.estimated_value > 0:
        # Financed principal: requested minus down payment — the same
        # basis create_loan books and the sizer uses.
        financed = app.requested_amount - app.down_payment
        ltv = financed / appraisal.estimated_value * 100
        cap = _application_ltv_cap(conn, app)
        if ltv > cap:
            warnings.append(
                f"Loan-to-value against the appraised value is {ltv:.1f}%, "
                f"above the product cap of {cap:g}%")
    # Cycle 25: affordability — the same monthly payment the sizer
    # prices for these terms (post-grace, on the financed principal)
    # against the borrower's monthly income, capped by the fund
    # settings. The setting used to exist without anything enforcing
    # it: a case could pass every other check while the payment took
    # over half the borrower's income. Like the other warnings it
    # only fires on a Done appraisal, and it warns rather than blocks.
    financed = max(0.0, app.requested_amount - app.down_payment)
    payment = sizer_calculate(financed, app.annual_rate_pct,
                              app.term_years, 0.0,
                              app.grace_years)["monthly_payment"]
    afford_cap = _fund_affordability_cap(conn)
    if payment > 0:
        if app.monthly_income > 0:
            pct = payment / app.monthly_income * 100
            if pct > afford_cap:
                warnings.append(
                    f"Monthly payment (ETB {_grouped_number(payment)}) is "
                    f"{pct:.1f}% of monthly income "
                    f"(ETB {_grouped_number(app.monthly_income)}), above the "
                    f"{afford_cap:g}% affordability cap")
        else:
            warnings.append(
                f"Monthly payment (ETB {_grouped_number(payment)}) cannot be "
                f"covered by a monthly income of ETB 0")
    return warnings


def _with_warnings(conn: sqlite3.Connection, app: Application) -> Application:
    """Return a copy of the application with its warnings computed.

    The stored row is never touched: warnings are derived on read, so
    a later appraisal change is reflected by the next read.
    """
    return app.model_copy(update={"warnings": compute_application_warnings(conn, app)})


def _latest_followup_action(conn: sqlite3.Connection, loan_id: str) -> str:
    """next_action of the latest follow-up for a loan (Cycle 10).

    Latest by created_at, then id (follow-up ids embed a millisecond
    timestamp, so same-day follow-ups order correctly). Only
    follow-ups that actually name a next action count — a later
    follow-up with an empty action does not erase an earlier named
    one. "" when the loan has no follow-up with an action.
    """
    followups = [f for f in _all(conn, "followups", FollowUp)
                 if f.loan_id == loan_id and f.next_action]
    if not followups:
        return ""
    return max(followups, key=lambda f: (f.created_at, f.id)).next_action


def _with_loan_note_actions(conn: sqlite3.Connection, loan: Loan) -> Loan:
    """Fill empty nextAction on a loan's embedded notes (Cycle 10).

    The action lives on the follow-up record; a note added without
    one shows the latest follow-up's named next action instead of "".
    A note that already names its own action is never overwritten.
    The stored row is never touched — this is derived on read.
    """
    if not loan.notes or all(n.nextAction for n in loan.notes):
        return loan
    action = _latest_followup_action(conn, loan.id)
    if not action:
        return loan
    notes = [n if n.nextAction else n.model_copy(update={"nextAction": action})
             for n in loan.notes]
    return loan.model_copy(update={"notes": notes})


def get_applications() -> list[Application]:
    with _LOCK, _connect() as conn:
        _init(conn)
        return [_with_warnings(conn, a) for a in _all(conn, "applications", Application)]


def list_applications_lite() -> list[dict]:
    """List payload for the operate UI: no per-row warning scan, trim fat fields."""
    with _LOCK, _connect() as conn:
        _init(conn)
        rows = _all_raw(conn, "applications")
    out: list[dict] = []
    for d in rows:
        notes = d.get("notes") or []
        d["notes"] = notes[-1:] if notes else []
        d["milestones"] = []
        d["warnings"] = []
        out.append(d)
    return out


def get_application(app_id: str) -> Application | None:
    with _LOCK, _connect() as conn:
        _init(conn)
        app = _get(conn, "applications", Application, app_id)
        return _with_warnings(conn, app) if app is not None else None


def update_application(app_id: str, patch: dict, actor: str = "Officer") -> Application | None:
    with _LOCK, _connect() as conn:
        _init(conn)
        app = _get(conn, "applications", Application, app_id)
        if app is None:
            return None
        data = app.model_dump()
        changes: list[str] = []
        for key, value in patch.items():
            # None clears a link (appraisal_id and product_id are the
            # only nullable fields a PATCH may set); every other field
            # keeps its old skip-None rule.
            if key in data and (value is not None or key in ("appraisal_id", "product_id")):
                if data[key] != value:
                    changes.append(f"{key}: {data[key]} -> {value}")
                data[key] = value
        updated = Application.model_validate(data)
        _save(conn, "applications", updated)
        if changes:
            # A PATCH can change financial terms and the derived status, so
            # the old -> new values belong in the audit trail, not just in
            # the row. (The decision itself is a separate, gated event.)
            log_audit(actor, "Application updated", "application", app_id,
                      "; ".join(changes))
        return _with_warnings(conn, updated)


def add_application_note(app_id: str, text: str, next_action: str, author: str) -> Application | None:
    with _LOCK, _connect() as conn:
        _init(conn)
        app = _get(conn, "applications", Application, app_id)
        if app is None:
            return None
        app.notes.append(FollowUpNote(
            id=f"n-{int(datetime.datetime.now().timestamp() * 1000)}",
            # FollowUpNote's field is camelCase nextAction; passing
            # next_action= was silently dropped by Pydantic (extra is
            # ignored), so every note stored "" — the Cycle 9
            # "next action: none recorded" bug.
            text=text, nextAction=next_action, created_at=_today(), author=author))
        _save(conn, "applications", app)
        # Cycle 23: a note is an officer action like any other — it
        # belongs in the audit trail (previously notes were the one
        # step of the demo flow that left no trace).
        log_audit(author, "Application note added", "application", app_id, text,
                  details=f"next_action: {next_action}" if next_action else "")
        return _with_warnings(conn, app)


def create_application(data: dict) -> Application:
    """Create an application with all five required documents incomplete."""
    with _LOCK, _connect() as conn:
        _init(conn)
        existing = _all(conn, "applications", Application)
        new_id = f"ZT-{_next_num(existing, 'ZT', 1001)}"
        labels = [
            ("id", "National ID / Kebele ID"),
            ("income", "Proof of income (3 months)"),
            ("bank", "Bank statements (6 months)"),
            ("title", "Property title deed"),
            ("photo", "Property photos"),
        ]
        from .schemas import DocumentItem
        app = Application(
            id=new_id, document_owner=data.get("document_owner"),
            applicant_name=data["applicant_name"], phone=data.get("phone", ""),
            email=data.get("email", ""), monthly_income=data["monthly_income"],
            requested_amount=data["requested_amount"], down_payment=data.get("down_payment", 0),
            property_value=data["property_value"], property_type=data.get("property_type", "Project site"),
            location=data.get("location", ""), term_years=data["term_years"],
            annual_rate_pct=data["annual_rate_pct"], status="New",
            created_at=_today(), decision=None,
            documents=[DocumentItem(id=i, label=l, required=True, complete=False) for i, l in labels],
            notes=[], appraisal_id=None,
            product_id=data.get("product_id"),
            sector=data.get("sector"), project_name=data.get("project_name"),
            grace_years=data.get("grace_years", 0), collateral=data.get("collateral"),
            milestones=data.get("milestones", []),
        )
        _save(conn, "applications", app)
        log_audit("Officer", "Application created", "application", app.id,
                  f"{app.applicant_name} — ETB {app.requested_amount:,.0f} requested.")
        return _with_warnings(conn, app)


def create_loan(application_id: str, start_date: str | None = None) -> Loan:
    """Book a loan from an Approved application. Raises KeyError / ValueError.

    PRINCIPAL RULE (Cycle 4, unified with the frontend): the loan books
    the FINANCED amount — ``max(0, requested_amount - down_payment)``.
    The borrower only borrows what they have not already paid as
    equity; this is the same basis the sizer scenarios use and the
    frontend's local booking flow uses, and the basis the seeded loans
    carry (LN-2001 1,100,000 / LN-2002 900,000 / LN-2003 1,400,000).
    LN-2004 is the one exception: its ETB 900,000 predates its
    application ZT-1002 (a later top-up request) and is a historical
    principal, not derived from that application — do not re-derive it.

    DUPLICATE RULE (Cycle 14, mirroring the frontend's
    ``loanBookedFromApplication`` in src/lib/rules.ts): a loan only
    counts as already booked from this application when it started on
    or after the application was created. Demo data reuses an
    application id for a borrower's earlier loan (LN-2002 starts
    2026-10-01, before ZT-1001 was created 2026-11-20; same shape for
    ZT-1002 / LN-2004), and that prior loan is history, not this
    application's booking — it must not block booking. Booking twice
    for the same application still 422s, because the first booking's
    start date is on/after the application's created date.

    The schedule covers the full term (``term_years * 12`` instalments —
    previously only 12 were generated regardless of term). It mirrors the
    frontend's amortisation model: during the grace period instalments
    are interest-only (DBE construction phase, flagged ``interest_only``),
    then the principal amortises over the remaining term, so the regular
    monthly payment is the post-grace amortising payment. Sector and
    grace years are copied from the application onto the loan.
    """
    import datetime as _dt
    with _LOCK, _connect() as conn:
        _init(conn)
        app = _get(conn, "applications", Application, application_id)
        if app is None:
            raise KeyError(application_id)
        if app.decision is None or app.decision.outcome != "Approved":
            raise ValueError("Loan can only be booked from an Approved application")
        existing = _all(conn, "loans", Loan)
        # Cycle 14: only a loan that started on/after the application
        # was created counts as booked FROM this application. A loan
        # starting earlier is the borrower's prior history (LN-2002 /
        # LN-2004 in the seed) and must not block booking. ISO date
        # strings compare lexicographically — the same comparison the
        # frontend's loanBookedFromApplication does.
        if any(l.application_id == application_id
               and l.start_date >= app.created_at for l in existing):
            raise ValueError("A loan already exists for this application")
        loan_id = f"LN-{_next_num(existing, 'LN', 2001)}"
        # Financed amount: what the borrower actually borrows after
        # their equity (down payment). Never negative.
        principal = max(0, app.requested_amount - app.down_payment)
        # Cycle 21 (live sweep): a zero (or negative) financed amount
        # is not a loan — the down payment covers the whole request,
        # so there is nothing to borrow. Booking it used to succeed
        # with 201 and create a 0-principal loan with 120+ instalments
        # of ETB 0.00. The create/PATCH guards reject down >
        # requested at the input; this is the backstop for any
        # application that reaches booking with nothing to finance
        # (e.g. down == requested, 100% equity).
        if principal <= 0:
            raise ValueError(
                "Nothing to borrow: the down payment covers the full "
                "requested amount")
        n = app.term_years * 12
        # Grace months are capped so at least one amortising month remains.
        grace_months = min(max(0, app.grace_years * 12), n - 1) if n > 1 else 0
        amort_months = max(1, n - grace_months)
        r = app.annual_rate_pct / 12 / 100
        if app.annual_rate_pct == 0:
            monthly = principal / amort_months
        else:
            f = (1 + r) ** amort_months
            monthly = principal * r * f / (f - 1)
        interest_only_amount = round(principal * r, 2) if r else 0.0
        if start_date is None:
            start = _dt.date.today()
        else:
            try:
                start = _dt.date.fromisoformat(start_date)
            except ValueError:
                # The router maps ValueError to 422; a raw "Invalid
                # isoformat string" tells the caller nothing useful.
                raise ValueError("start_date must be a valid YYYY-MM-DD date")
        payments = []
        for i in range(n):
            y = start.year + (start.month - 1 + i) // 12
            m = (start.month - 1 + i) % 12 + 1
            due = _dt.date(y, m, start.day if start.day <= 28 else 28)
            is_grace = i < grace_months
            payments.append(Payment(
                id=f"{loan_id}-P{i + 1}", due_date=due.isoformat(),
                amount=interest_only_amount if is_grace else round(monthly, 2),
                status="Due" if i == 0 else "Upcoming",
                interest_only=is_grace))
        loan = Loan(id=loan_id, application_id=application_id, borrower_name=app.applicant_name,
                    principal=principal, annual_rate_pct=app.annual_rate_pct,
                    term_years=app.term_years, start_date=start.isoformat(),
                    monthly_payment=round(monthly, 2), payments=payments,
                    watchlist="Green", watch_reasons=[], notes=[],
                    sector=app.sector, grace_years=app.grace_years,
                    disbursement_stage=None)
        _save(conn, "loans", loan)
        log_audit("Officer", "Loan booked", "loan", loan_id,
                  f"Booked from approved application {application_id}, "
                  f"principal ETB {principal:,.0f}, {n} instalments"
                  + (f", {grace_months} interest-only grace months." if grace_months else "."))
        # Cycle 24: booking used to happen silently — tell the officer.
        _create_notification(
            conn, f"Loan booked: {app.applicant_name}",
            f"{loan_id} booked from {application_id} — ETB {principal:,.0f}, "
            f"{n} instalments.", f"/loans/{loan_id}")
        return loan


# ---------------------------------------------------------------------------
# Decisions — blocked until the linked appraisal is Done.
# ---------------------------------------------------------------------------

class DecisionBlocked(Exception):
    """Raised when a decision cannot be recorded yet (HTTP 422)."""


def save_decision(app_id: str, outcome: str, note: str, decided_by: str) -> Application:
    """Record a decision. Only an *approval* needs a Done appraisal:
    declining or asking for more information is safe without one (no
    money moves), so those outcomes are not blocked by a pending
    appraisal. Raises KeyError / ValueError / DecisionBlocked."""
    with _LOCK, _connect() as conn:
        _init(conn)
        app = _get(conn, "applications", Application, app_id)
        if app is None:
            raise KeyError(app_id)
        if app.decision is not None:
            raise ValueError("Application already decided")
        if outcome == "Approved":
            if app.appraisal_id:
                appraisal = _get(conn, "appraisals", Appraisal, app.appraisal_id)
                if appraisal is None or appraisal.status != "Done":
                    raise DecisionBlocked(
                        "Decision blocked: the linked appraisal must be Done "
                        "before an approval can be recorded.")
            else:
                raise DecisionBlocked(
                    "Decision blocked: an approval needs a completed appraisal first.")
            if not app.documents or any(
                d.required and not (d.complete and d.stage == "approved" and d.reviewed_by and
                    conn.execute("SELECT 1 FROM attachments WHERE app_id=? AND doc_id=? AND revision=?",
                                 (app_id, d.id, d.revision)).fetchone())
                for d in app.documents
            ):
                raise DecisionBlocked("All required attachments must pass AI validation and officer approval.")
        app.decision = Decision(outcome=outcome, note=note,
                                decided_at=_today(), decided_by=decided_by)
        old_status = app.status
        app.status = "Decided"
        _save(conn, "applications", app)
        log_audit(decided_by, f"Decision: {outcome}", "application", app_id, note,
                  details=f"status: {old_status} -> Decided")
        # Cycle 24: decisions used to happen silently — tell the
        # officer. All three outcomes notify (an approval, a decline
        # and a request for more information are all worth seeing).
        if outcome == "Approved":
            _create_notification(
                conn, f"Application approved: {app.applicant_name}",
                f"{app_id} approved — ETB "
                f"{max(0, app.requested_amount - app.down_payment):,.0f} to be financed.",
                f"/applications/{app_id}")
        elif outcome == "Declined":
            _create_notification(
                conn, f"Application declined: {app.applicant_name}",
                f"{app_id} declined — {note}", f"/applications/{app_id}")
        else:  # "Request more info"
            _create_notification(
                conn, f"More information requested: {app.applicant_name}",
                f"{app_id} — {note}", f"/applications/{app_id}")
        return _with_warnings(conn, app)


# ---------------------------------------------------------------------------
# Appraisals
# ---------------------------------------------------------------------------

def get_appraisals() -> list[Appraisal]:
    with _LOCK, _connect() as conn:
        _init(conn)
        return _all(conn, "appraisals", Appraisal)


def list_appraisals_lite() -> list[dict]:
    """List payload without Pydantic re-validation.

    Keeps comparables and basis: the operate UI reads appraisals from this list
    (comparables page, appraisal detail, decision gate) and PATCHes them back,
    so trimming here showed zero comparables and wiped them on the next save.
    """
    with _LOCK, _connect() as conn:
        _init(conn)
        return _all_raw(conn, "appraisals")


def get_appraisal(appraisal_id: str) -> Appraisal | None:
    with _LOCK, _connect() as conn:
        _init(conn)
        return _get(conn, "appraisals", Appraisal, appraisal_id)


def save_appraisal(appraisal: Appraisal) -> Appraisal:
    with _LOCK, _connect() as conn:
        _init(conn)
        _save(conn, "appraisals", appraisal)
        # Link the appraisal to its application so the decision gate can see it.
        app = _get(conn, "applications", Application, appraisal.application_id)
        if app is not None and app.appraisal_id != appraisal.id:
            app.appraisal_id = appraisal.id
            _save(conn, "applications", app)
        return appraisal


def complete_appraisal(appraisal_id: str, actor: str = "Appraiser") -> Appraisal | None:
    """Mark an appraisal Done (unblocks approvals) and audit the event.

    Cycle 21 (live sweep): completing an already-Done appraisal used
    to write a second "Appraisal completed" audit entry every time.
    A re-complete is now an idempotent no-op — the appraisal is
    returned unchanged and nothing is logged.
    """
    with _LOCK, _connect() as conn:
        _init(conn)
        appraisal = _get(conn, "appraisals", Appraisal, appraisal_id)
        if appraisal is None:
            return None
        if appraisal.status == "Done":
            return appraisal
        old_status = appraisal.status
        appraisal.status = "Done"
        _save(conn, "appraisals", appraisal)
        log_audit(actor, "Appraisal completed", "appraisal", appraisal_id,
                  f"Valued at ETB {appraisal.estimated_value:,.0f} "
                  f"({appraisal.confidence} confidence, {appraisal.basis}).",
                  details=f"status: {old_status} -> Done")
        return appraisal


# ---------------------------------------------------------------------------
# Loans & payments
# ---------------------------------------------------------------------------

def get_loans() -> list[Loan]:
    with _LOCK, _connect() as conn:
        _init(conn)
        return [_with_loan_note_actions(conn, l) for l in _all(conn, "loans", Loan)]


def list_loans_lite() -> list[dict]:
    """List payload: action payments only (detail route keeps full schedule)."""
    with _LOCK, _connect() as conn:
        _init(conn)
        rows = _all_raw(conn, "loans")
    for d in rows:
        notes = d.get("notes") or []
        d["notes"] = notes[-1:] if notes else []
        payments = d.get("payments") or []
        d["payments"] = [p for p in payments if p.get("status") in ("Due", "Missed")]
    return rows


def get_loan(loan_id: str) -> Loan | None:
    with _LOCK, _connect() as conn:
        _init(conn)
        loan = _get(conn, "loans", Loan, loan_id)
        return _with_loan_note_actions(conn, loan) if loan is not None else None


def mark_payment(loan_id: str, payment_id: str, status: str,
                 actor: str = "Officer", note: str = "") -> Loan | None:
    with _LOCK, _connect() as conn:
        _init(conn)
        loan = _get(conn, "loans", Loan, loan_id)
        if loan is None:
            return None
        payment: Payment | None = next((p for p in loan.payments if p.id == payment_id), None)
        if payment is None:
            return None
        previous = payment.status
        payment.status = status  # type: ignore[assignment]
        payment.paid_date = _today() if status == "Paid" else None
        # Re-derive the watchlist from the CURRENT missed count every time,
        # so a loan recovers when a missed payment is caught up (previously
        # Amber/Red stuck forever) and derived reasons never go stale.
        # Free-text reasons recorded by officers are kept.
        derived = {"One missed payment", "Two or more missed payments"}
        loan.watch_reasons = [r for r in loan.watch_reasons if r not in derived]
        missed = sum(1 for p in loan.payments if p.status == "Missed")
        if missed >= 2:
            loan.watchlist = "Red"
            loan.watch_reasons.append("Two or more missed payments")
        elif missed == 1:
            loan.watchlist = "Amber"
            loan.watch_reasons.append("One missed payment")
        else:
            loan.watchlist = "Green"
        _save(conn, "loans", loan)
        # The old -> new status stays in the entry even when the officer
        # supplies their own note (previously a supplied note replaced
        # the transition entirely).
        log_audit(actor, f"Payment {payment_id} marked {status}", "payment",
                  payment_id,
                  (note + " " if note else "") +
                  f"{loan.borrower_name} ({loan_id}): {previous} -> {status}.",
                  details=f"loan_id={loan_id}")
        # Cycle 24: a missed payment used to happen silently — tell
        # the officer, but only on the transition INTO Missed. A
        # re-mark of an already-Missed payment, or marking Paid, must
        # not spam a second notification for the same event.
        if status == "Missed" and previous != "Missed":
            _create_notification(
                conn, f"Payment missed: {loan.borrower_name}",
                f"{loan_id} {payment_id} missed (due {payment.due_date}) — "
                f"{missed} missed, watchlist {loan.watchlist}.",
                f"/loans/{loan_id}")
        return _with_loan_note_actions(conn, loan)


def add_loan_note(loan_id: str, text: str, next_action: str, author: str) -> Loan | None:
    with _LOCK, _connect() as conn:
        _init(conn)
        loan = _get(conn, "loans", Loan, loan_id)
        if loan is None:
            return None
        loan.notes.append(FollowUpNote(
            id=f"n-{int(datetime.datetime.now().timestamp() * 1000)}",
            # Same camelCase fix as add_application_note: next_action=
            # was silently dropped, so the note stored "".
            text=text, nextAction=next_action, created_at=_today(), author=author))
        _save(conn, "loans", loan)
        # Cycle 23: loan notes are officer actions too — audit them
        # (same gap as application notes: no trail entry until now).
        log_audit(author, "Loan note added", "loan", loan_id, text,
                  details=f"next_action: {next_action}" if next_action else "")
        return _with_loan_note_actions(conn, loan)


# ---------------------------------------------------------------------------
# Expansion: generic entity helpers + new domains
# ---------------------------------------------------------------------------
from .schemas import (  # noqa: E402
    AlertItem, Borrower, DemoUser, FollowUp, FundSettings, LoanProduct,
    NotificationItem, ReportItem, SizerScenario, UserRecord,
)


def _list(table: str, model):
    with _LOCK, _connect() as conn:
        _init(conn)
        return _all(conn, table, model)


def _one(table: str, model, item_id: str):
    with _LOCK, _connect() as conn:
        _init(conn)
        return _get(conn, table, model, item_id)


def _put(table: str, item):
    with _LOCK, _connect() as conn:
        _init(conn)
        _save(conn, table, item)
        return item


def _delete(table: str, item_id: str) -> bool:
    with _LOCK, _connect() as conn:
        _init(conn)
        if table == "applications":
            conn.execute("DELETE FROM attachments WHERE app_id=?", (item_id,))
        cur = conn.execute(f"DELETE FROM {table} WHERE id = ?", (item_id,))
        conn.commit()
        return cur.rowcount > 0


def get_products(): return _list("products", LoanProduct)
def get_product(pid): return _one("products", LoanProduct, pid)
def save_product(p): return _put("products", p)
def delete_product(pid): return _delete("products", pid)

def get_borrowers(): return _list("borrowers", Borrower)
def get_borrower(bid): return _one("borrowers", Borrower, bid)
def save_borrower(b): return _put("borrowers", b)

def get_scenarios(): return _list("scenarios", SizerScenario)
def get_scenario(sid): return _one("scenarios", SizerScenario, sid)
def save_scenario(sc): return _put("scenarios", sc)
def delete_scenario(sid): return _delete("scenarios", sid)

def get_alerts(): return _list("alerts", AlertItem)
def get_alert(aid): return _one("alerts", AlertItem, aid)
def save_alert(a): return _put("alerts", a)

def get_notifications(): return _list("notifications", NotificationItem)
def get_notification(nid): return _one("notifications", NotificationItem, nid)
def save_notification(n): return _put("notifications", n)

def get_followups(): return _list("followups", FollowUp)
def save_followup(f): return _put("followups", f)

def _public_user(record: UserRecord) -> DemoUser:
    return DemoUser(
        id=record.id, name=record.name, email=record.email,
        role=record.role, active=record.active,
    )


def get_users() -> list[DemoUser]:
    return [_public_user(u) for u in _list("users", UserRecord)]


def get_user(uid: str) -> DemoUser | None:
    record = _one("users", UserRecord, uid)
    return _public_user(record) if record else None


def get_user_record(uid: str) -> UserRecord | None:
    return _one("users", UserRecord, uid)


def get_user_record_by_email(email: str) -> UserRecord | None:
    needle = email.strip().lower()
    for user in _list("users", UserRecord):
        if user.email.lower() == needle:
            return user
    return None


def set_user_password_hash(uid: str, password_hash: str) -> UserRecord | None:
    record = get_user_record(uid)
    if record is None:
        return None
    updated = record.model_copy(update={"password_hash": password_hash})
    return _put("users", updated)


def save_user(u: DemoUser | UserRecord):
    if isinstance(u, UserRecord):
        return _put("users", u)
    existing = get_user_record(u.id)
    record = UserRecord(
        **u.model_dump(),
        password_hash=existing.password_hash if existing else "",
    )
    return _put("users", record)

def get_reports(): return _list("reports", ReportItem)
def get_report(rid): return _one("reports", ReportItem, rid)

def get_settings() -> FundSettings:
    with _LOCK, _connect() as conn:
        _init(conn)
        row = conn.execute("SELECT data FROM settings WHERE id = 'default'").fetchone()
        return FundSettings.model_validate_json(row["data"]) if row else FundSettings()

def save_settings(settings: FundSettings) -> FundSettings:
    with _LOCK, _connect() as conn:
        _init(conn)
        conn.execute("INSERT INTO settings (id, data) VALUES ('default', ?) "
                     "ON CONFLICT(id) DO UPDATE SET data = excluded.data",
                     (settings.model_dump_json(),))
        conn.commit()
        return settings


def delete_application(app_id: str) -> bool:
    return _delete("applications", app_id)


def submit_application(app_id: str):
    with _LOCK, _connect() as conn:
        _init(conn)
        app = _get(conn, "applications", Application, app_id)
        if app is None:
            return None
        if app.decision is None:
            old_status = app.status
            required = [d for d in app.documents if d.required]
            app.status = "Ready to decide" if all(d.complete for d in required) else "Missing docs"
            if app.status != old_status:
                log_audit("Officer", "Application submitted", "application", app_id,
                          f"Status: {old_status} -> {app.status}.")
        # Cycle 27 (deliberate, not a gap): a submit that changes
        # nothing writes NO audit entry. A no-change submit is not an
        # event — status, documents and decision are all untouched —
        # and logging it would spam the trail on every double-click
        # and inflate "Application submitted" counts (Cycle 4 pins
        # exactly one entry for a status-changing submit). Same rule
        # as the Cycle 21 idempotent appraisal re-complete and the
        # Cycle 4 no-change PATCH, which both write nothing.
        _save(conn, "applications", app)
        return _with_warnings(conn, app)


def application_history(app_id: str) -> list[dict]:
    """Demo timeline for an application, derived from its stored state."""
    app = get_application(app_id)
    if app is None:
        return []
    events = [{"date": app.created_at, "actor": "Officer", "action": "Application created", "target": app_id}]
    for n in app.notes:
        events.append({"date": n.created_at, "actor": n.author, "action": f"Note: {n.text}", "target": app_id})
    if app.decision:
        events.append({"date": app.decision.decided_at, "actor": app.decision.decided_by,
                       "action": f"Decision: {app.decision.outcome} — {app.decision.note}", "target": app_id})
    return sorted(events, key=lambda e: e["date"])


def _amortisation_rows(principal: float, annual_rate_pct: float, years: int,
                        extra: float = 0.0, grace_years: int = 0):
    """One month-by-month amortisation simulation, shared by
    ``loan_schedule`` and ``sizer_calculate`` so the two can never drift
    apart (Cycle 3 they were computed two ways and differed by a few
    cents). Mirrors the frontend's ``amortizationSchedule`` in
    src/lib/loan-math.ts: the grace months are interest-only (the balance
    does not move; any extra payment goes straight to principal), then
    the loan amortises over the remaining term at the post-grace payment.

    Returns ``(rows, grace_months, monthly)`` where each row is rounded
    to 2dp (payment / principal / interest / balance / interest_only)
    and the balance is tracked unrounded, exactly like the frontend —
    so totals are the sum of the rounded rows, and the sizer totals,
    the schedule totals and the frontend's ``scheduleTotals`` agree to
    the cent. The grace period is capped so at least one amortising
    month remains.
    """
    n = years * 12
    grace_months = min(max(0, grace_years * 12), n - 1) if n > 1 else 0
    amort_months = max(1, n - grace_months)
    monthly = _amortising_payment(principal, annual_rate_pct, amort_months) + extra
    r = annual_rate_pct / 12 / 100
    balance = principal
    rows: list[dict] = []
    for month in range(1, n + 1):
        interest = balance * r
        if month <= grace_months:
            principal_paid = min(balance, extra)
            payment = interest + principal_paid
            interest_only = True
        else:
            this_payment = min(monthly, balance + interest)
            principal_paid = this_payment - interest
            if principal_paid >= balance:
                principal_paid = balance
                this_payment = interest + principal_paid
            payment = this_payment
            interest_only = False
        balance = max(0.0, balance - principal_paid)
        rows.append({"month": month, "payment": round(payment, 2),
                     "principal": round(principal_paid, 2),
                     "interest": round(interest, 2),
                     "balance": round(balance, 2),
                     "interest_only": interest_only})
        if balance <= 0.005:
            break
    return rows, grace_months, monthly


def sizer_calculate(principal: float, annual_rate_pct: float, years: int,
                    extra: float = 0.0, grace_years: int = 0) -> dict:
    """Amortising-loan maths, grace-aware. ``monthly_payment`` is what the
    borrower pays each month once the grace period ends (the loan
    amortises over the term left after the grace period, mirroring the
    frontend's ``amortisingPayment``); during the grace period only the
    interest is due (``grace_interest_only`` per month). Totals are the
    sum of the simulated schedule rows (see ``_amortisation_rows``), so
    they agree to the cent with ``loan_schedule`` for the same loan and
    with the frontend's ``scheduleTotals`` — the old closed-form totals
    differed from the row sums by a few cents. ``grace_years=0``
    reproduces the old no-grace results exactly.
    """
    n = years * 12
    if n <= 0 or principal <= 0:
        return {"monthly_payment": 0.0, "total_interest": 0.0, "total_cost": 0.0,
                "months": 0, "first_month_interest": 0.0,
                "grace_months": 0, "grace_interest_only": 0.0}
    r = annual_rate_pct / 12 / 100
    rows, grace_months, monthly = _amortisation_rows(
        principal, annual_rate_pct, years, extra, grace_years)
    total_cost = round(sum(row["payment"] for row in rows), 2)
    # Sum of the rounded row interest, like the frontend's scheduleTotals
    # — NOT total_cost minus principal, which differs by up to ~ETB 0.50
    # because each row is rounded independently.
    total_interest = round(sum(row["interest"] for row in rows), 2)
    grace_interest_only = round(principal * r, 2) if (r and grace_months) else 0.0
    return {
        "monthly_payment": round(monthly, 2),
        "total_interest": total_interest,
        "total_cost": total_cost,
        "months": len(rows),
        "first_month_interest": round(principal * annual_rate_pct / 12 / 100, 2),
        "grace_months": grace_months,
        "grace_interest_only": grace_interest_only,
    }


def dashboard_stats() -> dict:
    apps = get_applications()
    aprs = get_appraisals()
    loans = get_loans()
    missed = sum(1 for l in loans for p in l.payments if p.status == "Missed")
    return {
        "applications_waiting": sum(1 for a in apps if a.status != "Decided"),
        "decisions_ready": sum(1 for a in apps if a.status == "Ready to decide"),
        "appraisals_pending": sum(1 for a in aprs if a.status != "Done"),
        "loans_at_risk": sum(1 for l in loans if l.watchlist != "Green"),
        "total_loans": len(loans),
        "portfolio_etb": sum(l.principal for l in loans),
        # Cycle 23: live cash actually disbursed (sum of Disbursed
        # tranches across the book). Previously the dashboard had no
        # disbursed figure at all, and /api/reports/summary's
        # total_disbursed is the static seeded reports' BOOKED
        # principal (ETB 5,400,000), not cash out the door — the two
        # must not be confused.
        "total_disbursed_etb": sum(
            milestone_totals(l.id)["total_disbursed_etb"] for l in loans),
        "missed_payments": missed,
        "due_today": sum(1 for l in loans for p in l.payments if p.status == "Due"),
    }


def all_payments() -> list[dict]:
    out = []
    for loan in get_loans():
        for p in loan.payments:
            out.append({"loan_id": loan.id, "borrower_name": loan.borrower_name,
                        "payment": p.model_dump()})
    return out


RISK_SCORING_VERSION = "2026-12-cycle1"

# The scoring rules, in one place, so the endpoint, the docs and the
# tests all describe the same thing. Points are additive, capped at 100.
RISK_SCORING_RULES = [
    {"rule": "Missed payments", "detail": "+30 points per missed payment, capped at 60",
     "points_per_unit": 30, "cap": 60},
    {"rule": "Payment past its due date but not yet marked missed",
     "detail": "+15 points if any instalment with status Due has a due date before today",
     "points_per_unit": 15, "cap": 15},
    {"rule": "Age of the oldest missed payment",
     "detail": "+5 points per 30 days since the oldest missed due date, capped at 15",
     "points_per_unit": 5, "cap": 15},
]
RISK_LEVELS = [
    {"level": "High", "min_score": 60},
    {"level": "Medium", "min_score": 30},
    {"level": "Low", "min_score": 0},
]


def risk_score(loan_id: str) -> dict | None:
    """Transparent early-warning score (0-100) for one loan.

    Every point is explained in ``components``: the score is the sum of
    the components, so an officer can see exactly why a loan is flagged.
    The stored watchlist (Green/Amber/Red) is reported but is NOT an
    input — it is itself derived from the missed count, and counting it
    as well double-counted the same missed payments.
    """
    loan = get_loan(loan_id)
    if loan is None:
        return None
    today = datetime.date.today()
    missed = [p for p in loan.payments if p.status == "Missed"]
    past_due = [p for p in loan.payments
                if p.status == "Due" and p.due_date < today.isoformat()]
    missed_points = min(60, len(missed) * 30)
    past_due_points = 15 if past_due else 0
    age_points = 0
    oldest_age_days = 0
    if missed:
        oldest = min(p.due_date for p in missed)
        oldest_age_days = max(0, (today - datetime.date.fromisoformat(oldest)).days)
        age_points = min(15, (oldest_age_days // 30) * 5)
    components = [
        {"rule": "Missed payments: +30 each (max 60)", "value": len(missed), "points": missed_points},
        {"rule": "Payment past due date but not yet marked missed: +15",
         "value": len(past_due), "points": past_due_points},
        {"rule": "Age of oldest missed payment: +5 per 30 days overdue (max 15)",
         "value": oldest_age_days, "points": age_points},
    ]
    score = min(100, sum(c["points"] for c in components))
    reasons = list(loan.watch_reasons)
    if missed:
        reasons.append(f"{len(missed)} missed payment(s)")
    if past_due:
        reasons.append(f"{len(past_due)} payment(s) past due date")
    return {"loan_id": loan_id, "borrower_name": loan.borrower_name,
            "watchlist": loan.watchlist, "risk_score": score,
            "level": "High" if score >= 60 else "Medium" if score >= 30 else "Low",
            "reasons": reasons, "components": components,
            "missed_count": len(missed), "past_due_count": len(past_due),
            "scoring_version": RISK_SCORING_VERSION}


def risk_scores() -> list[dict]:
    """Risk scores for every loan, highest first."""
    scores = [risk_score(l.id) for l in get_loans()]
    return sorted((s for s in scores if s is not None),
                  key=lambda s: s["risk_score"], reverse=True)


# ---------------------------------------------------------------------------
# Disbursement milestones (staged DBE disbursement)
# ---------------------------------------------------------------------------

def get_milestones(loan_id: str) -> list[DisbursementMilestone]:
    return [m for m in _list("milestones", DisbursementMilestone) if m.loan_id == loan_id]


def get_milestone(milestone_id: str) -> DisbursementMilestone | None:
    return _one("milestones", DisbursementMilestone, milestone_id)


def milestone_totals(loan_id: str) -> dict:
    milestones = get_milestones(loan_id)
    planned = sum(m.amount_etb for m in milestones if m.status != "Rejected")
    disbursed = sum(m.amount_etb for m in milestones if m.status == "Disbursed")
    return {"total_planned_etb": planned, "total_disbursed_etb": disbursed,
            "remaining_etb": planned - disbursed,
            "count": len(milestones),
            "disbursed_count": sum(1 for m in milestones if m.status == "Disbursed")}


def _refresh_disbursement_stage(loan_id: str) -> None:
    """Keep Loan.disbursement_stage in step with disbursed tranches.

    The string names the disbursed / verified / pending split, e.g.
    ``Tranche 1 of 3 disbursed (1 verified, 1 pending) — ETB 600,000 of
    ETB 1,100,000``. A loan with no milestone rows keeps whatever stage
    label it already has (the seed labels for LN-2002/2003/2004 are
    descriptive text, not milestone-derived) — it must not be wiped to
    None just because no tranche exists yet.
    """
    loan = get_loan(loan_id)
    if loan is None:
        return
    if not get_milestones(loan_id):
        return
    totals = milestone_totals(loan_id)
    live = [m for m in get_milestones(loan_id) if m.status != "Rejected"]
    if totals["disbursed_count"] == 0:
        loan.disbursement_stage = None
    else:
        verified = sum(1 for m in live if m.status == "Verified")
        pending = sum(1 for m in live if m.status == "Pending")
        stage = (f"Tranche {totals['disbursed_count']} of {len(live)} disbursed")
        if verified or pending:
            stage += f" ({verified} verified, {pending} pending)"
        stage += (f" — ETB {totals['total_disbursed_etb']:,.0f} "
                  f"of ETB {loan.principal:,.0f}")
        loan.disbursement_stage = stage
    _put("loans", loan)


def _add_months(d: datetime.date, months: int) -> datetime.date:
    """``d`` plus ``months`` calendar months, keeping the day of month
    where the target month has it (31st -> 30th in April, 28th/29th in
    February)."""
    import calendar
    month = d.month - 1 + months
    y, m = d.year + month // 12, month % 12 + 1
    return datetime.date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _amortising_payment(principal: float, annual_rate_pct: float,
                        amort_months: int) -> float:
    """Monthly payment that repays ``principal`` over ``amort_months``
    months — the same formula the frontend's ``monthlyPayment`` uses."""
    if amort_months <= 0 or principal <= 0:
        return 0.0
    if annual_rate_pct == 0:
        return principal / amort_months
    r = annual_rate_pct / 12 / 100
    f = (1 + r) ** amort_months
    return principal * r * f / (f - 1)


def loan_schedule(loan_id: str) -> dict | None:
    """Full grace-aware amortisation schedule for one loan.

    Mirrors the frontend's ``amortizationSchedule`` in
    src/lib/loan-math.ts (extra payments = 0): the grace months are
    interest-only (DBE construction phase, balance unchanged), then the
    loan amortises over the remaining term, so the regular payment is
    the post-grace amount. Returns ``None`` when the loan does not exist.
    Each row carries its due date (start day of month preserved), the
    payment split into principal / interest, the remaining balance and
    whether it is an interest-only grace month.
    """
    loan = get_loan(loan_id)
    if loan is None:
        return None
    # One simulation shared with sizer_calculate (see _amortisation_rows):
    # the rows and totals here are exactly what the sizer returns for the
    # same principal / rate / term / grace.
    rows, grace_months, monthly = _amortisation_rows(
        loan.principal, loan.annual_rate_pct, loan.term_years, 0.0, loan.grace_years)
    r = loan.annual_rate_pct / 12 / 100
    # The interest-only amount due in each grace month; 0 when the loan
    # has no grace period (there is no grace month to pay it in).
    grace_interest_only = round(loan.principal * r, 2) if (r and grace_months) else 0.0
    start = datetime.date.fromisoformat(loan.start_date)
    dated = [{"month": row["month"],
              "due_date": _add_months(start, row["month"] - 1).isoformat(),
              "payment": row["payment"], "principal": row["principal"],
              "interest": row["interest"], "balance": row["balance"],
              "interest_only": row["interest_only"]} for row in rows]
    total_paid = round(sum(row["payment"] for row in rows), 2)
    total_interest = round(sum(row["interest"] for row in rows), 2)
    return {
        "loan_id": loan.id, "borrower_name": loan.borrower_name,
        "principal": loan.principal, "annual_rate_pct": loan.annual_rate_pct,
        "term_years": loan.term_years, "start_date": loan.start_date,
        "grace_years": loan.grace_years, "grace_months": grace_months,
        "monthly_payment": round(monthly, 2),
        "grace_interest_only": grace_interest_only,
        "schedule": dated,
        "totals": {"total_paid": total_paid, "total_interest": total_interest,
                   "months": len(rows)},
        # The stored instalment rows (the simplified first-6-months view
        # the loan book shows) are kept alongside for compatibility.
        "payments": [p.model_dump() for p in loan.payments],
        "disbursement_stage": loan.disbursement_stage,
    }


def create_milestone(loan_id: str, title: str, amount_etb: float,
                     due_date: str | None = None, note: str = "",
                     actor: str = "Officer") -> DisbursementMilestone:
    """Add a tranche. Raises KeyError (no loan) or ValueError (over-principal)."""
    import uuid
    loan = get_loan(loan_id)
    if loan is None:
        raise KeyError(loan_id)
    planned = milestone_totals(loan_id)["total_planned_etb"]
    if planned + amount_etb > loan.principal:
        raise ValueError(
            f"Tranches would total ETB {planned + amount_etb:,.0f}, more than "
            f"the loan principal of ETB {loan.principal:,.0f}.")
    milestone = DisbursementMilestone(
        id=f"MS-{uuid.uuid4().hex[:8]}", loan_id=loan_id, title=title,
        amount_etb=amount_etb, due_date=due_date, status="Pending",
        note=note, created_at=_today())
    _put("milestones", milestone)
    log_audit(actor, "Disbursement tranche added", "milestone", milestone.id,
              f"{title} — ETB {amount_etb:,.0f} for loan {loan_id}.",
              details=f"loan_id={loan_id}")
    return milestone


def verify_milestone(milestone_id: str, verified_by: str, note: str = "") -> DisbursementMilestone:
    """Pending -> Verified. Raises KeyError / ValueError (wrong state)."""
    milestone = get_milestone(milestone_id)
    if milestone is None:
        raise KeyError(milestone_id)
    if milestone.status != "Pending":
        raise ValueError(f"Only a Pending tranche can be verified (now {milestone.status})")
    milestone.status = "Verified"
    milestone.verified_by = verified_by
    milestone.verified_at = _today()
    if note:
        milestone.note = note
    _put("milestones", milestone)
    log_audit(verified_by, "Disbursement tranche verified", "milestone", milestone_id,
              (note + " " if note else "") +
              f"Pending -> Verified: {milestone.title} — ETB {milestone.amount_etb:,.0f}.",
              details=f"loan_id={milestone.loan_id}")
    return milestone


def disburse_milestone(milestone_id: str, actor: str = "Officer", note: str = "") -> DisbursementMilestone:
    """Verified -> Disbursed. Raises KeyError / ValueError (wrong state)."""
    milestone = get_milestone(milestone_id)
    if milestone is None:
        raise KeyError(milestone_id)
    if milestone.status != "Verified":
        raise ValueError(f"Only a Verified tranche can be disbursed (now {milestone.status})")
    milestone.status = "Disbursed"
    milestone.disbursed_at = _today()
    if note:
        milestone.note = note
    _put("milestones", milestone)
    _refresh_disbursement_stage(milestone.loan_id)
    log_audit(actor, "Disbursement tranche released", "milestone", milestone_id,
              (note + " " if note else "") +
              f"Verified -> Disbursed: {milestone.title} — ETB {milestone.amount_etb:,.0f} released.",
              details=f"loan_id={milestone.loan_id}")
    return milestone


def reject_milestone(milestone_id: str, actor: str = "Officer", note: str = "") -> DisbursementMilestone:
    """Pending/Verified -> Rejected (terminal). Raises KeyError / ValueError."""
    milestone = get_milestone(milestone_id)
    if milestone is None:
        raise KeyError(milestone_id)
    if milestone.status not in ("Pending", "Verified"):
        raise ValueError(f"Only a Pending or Verified tranche can be rejected (now {milestone.status})")
    old_status = milestone.status
    milestone.status = "Rejected"
    if note:
        milestone.note = note
    _put("milestones", milestone)
    _refresh_disbursement_stage(milestone.loan_id)
    log_audit(actor, "Disbursement tranche rejected", "milestone", milestone_id,
              (note + " " if note else "") +
              f"{old_status} -> Rejected: {milestone.title} — ETB {milestone.amount_etb:,.0f}.",
              details=f"loan_id={milestone.loan_id}")
    return milestone


def reset_demo() -> None:
    """Test helper: wipe every table and re-seed from demo data."""
    global _MEM_CONN
    with _LOCK, _connect() as conn:
        conn.execute("PRAGMA user_version=0")
        for table in ("attachments", "applications", "appraisals", "loans", "products", "borrowers",
                      "scenarios", "alerts", "notifications", "followups", "users",
                      "reports", "settings", "audit_log", "milestones"):
            conn.execute(f"DROP TABLE IF EXISTS {table}")
        conn.commit()
        _init(conn)
