"""Pydantic schemas for Zulu Fund — typed request/response models.

These are the API contract. The frontend's src/lib/api.ts mirrors these
shapes in TypeScript. When the store swaps from SQLite (demo) to
PostgreSQL, these schemas do not change.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

Role = Literal["Borrower", "Officer", "Appraiser"]
ApplicationStatus = Literal["New", "Missing docs", "Ready to decide", "Decided"]
DecisionOutcome = Literal["Approved", "Request more info", "Declined"]
AppraisalStatus = Literal["Not started", "In progress", "Done"]
Confidence = Literal["High", "Medium", "Low"]
PaymentStatus = Literal["Paid", "Missed", "Upcoming", "Due"]
Watchlist = Literal["Green", "Amber", "Red"]
DocumentValidationMode = Literal["synthetic_demo", "openai"]


class DocumentItem(BaseModel):
    id: str
    label: str
    required: bool = True
    complete: bool = False
    stage: Literal["submitted", "replacement_required", "missing", "ai_failed", "pending_review", "rejected", "approved"] = "missing"
    revision: str | None = None
    media_type: str | None = None
    ai_reason: str = ""
    validation_mode: DocumentValidationMode | None = None
    validation_notice: str = ""
    reviewed_by: str | None = None
    reviewed_at: str | None = None
    review_note: str = ""


class FollowUpNote(BaseModel):
    id: str
    text: str
    nextAction: str = ""
    created_at: str
    author: str


class Decision(BaseModel):
    outcome: DecisionOutcome
    note: str
    decided_at: str
    decided_by: str


class Application(BaseModel):
    document_owner: str | None = None
    id: str
    applicant_name: str
    phone: str
    email: str
    monthly_income: float
    requested_amount: float
    down_payment: float
    property_value: float
    property_type: str
    location: str
    term_years: int
    annual_rate_pct: float
    status: ApplicationStatus
    created_at: str
    decision: Decision | None = None
    documents: list[DocumentItem] = []
    notes: list[FollowUpNote] = []
    appraisal_id: str | None = None
    # Loan product this application is under (Cycle 12): the linked
    # product's max_ltv_pct is the LTV cap the decision warnings use.
    # None means no product link — warnings fall back to the fund-wide
    # cap in settings. Set at create or via PATCH; null unlinks.
    product_id: str | None = None
    # Decision warnings (Cycle 10): computed on read from the linked
    # appraisal and the fund LTV cap — never stored, never an input to
    # the decision. WARN, not block: a low appraisal or an LTV above
    # the cap surfaces here; officers keep full authority.
    warnings: list[str] = []
    # DBE-style project fields
    sector: str | None = None
    project_name: str | None = None
    grace_years: int = 0
    collateral: str | None = None
    milestones: list[str] = []


class ApplicationUpdate(BaseModel):
    monthly_income: float | None = Field(default=None, ge=0)
    requested_amount: float | None = Field(default=None, gt=0)
    down_payment: float | None = Field(default=None, ge=0)
    property_value: float | None = Field(default=None, gt=0)
    term_years: int | None = Field(default=None, ge=1, le=20)
    annual_rate_pct: float | None = Field(default=None, ge=0, le=40)
    grace_years: int | None = Field(default=None, ge=0, le=30)
    status: ApplicationStatus | None = None
    # Link to an appraisal. Null clears the link. The appraisal must exist
    # and belong to this application (validated in the router); the link is
    # what unblocks an approval, so a dangling id must never be stored.
    appraisal_id: str | None = None
    # Link to a loan product (Cycle 12). Null clears the link. The
    # product must exist (validated in the router); a dangling id must
    # never be stored. The linked product's max_ltv_pct is the LTV cap
    # the decision warnings use.
    product_id: str | None = None
    # Who made the change (recorded in the audit trail). Only sent when
    # the caller supplies it; omitted means "Officer".
    actor: str = "Officer"


class DecisionRequest(BaseModel):
    outcome: DecisionOutcome
    note: str = Field(min_length=3)
    decided_by: str = "Officer"


class DocumentReview(BaseModel):
    revision: str = Field(min_length=1)
    decision: Literal["approve", "reject"]
    note: str = Field(default="", max_length=500)


class NoteRequest(BaseModel):
    text: str = Field(min_length=3)
    next_action: str = ""
    author: str = "Officer"


class ComparableSale(BaseModel):
    id: str
    address: str
    sale_date: str
    price: float
    distance_km: float


class Appraisal(BaseModel):
    id: str
    application_id: str
    property_type: str
    location: str
    size_sqm: float = 0
    condition: str = "Good"
    comparables: list[ComparableSale] = []
    estimated_value: float
    basis: str = "Comparable sales"
    valuation_date: str
    confidence: Confidence = "Medium"
    status: AppraisalStatus


class AppraisalCreate(BaseModel):
    id: str | None = None
    application_id: str
    property_type: str
    location: str
    size_sqm: float = Field(ge=0, default=0)
    condition: str = "Good"
    comparables: list[ComparableSale] = []
    estimated_value: float = Field(gt=0)
    basis: str = "Comparable sales"
    valuation_date: str
    confidence: Confidence = "Medium"
    status: AppraisalStatus


class AppraisalUpdate(BaseModel):
    property_type: str | None = None
    location: str | None = None
    # Same bounds as create: a PATCH must not smuggle in a negative
    # valuation or size that create would reject (Cycle 5).
    size_sqm: float | None = Field(default=None, ge=0)
    condition: str | None = None
    comparables: list[ComparableSale] | None = None
    estimated_value: float | None = Field(default=None, gt=0)
    basis: str | None = None
    valuation_date: str | None = None
    confidence: Confidence | None = None
    status: AppraisalStatus | None = None


class Payment(BaseModel):
    id: str
    due_date: str
    amount: float
    status: PaymentStatus
    paid_date: str | None = None
    # True while the loan is in its grace period: this instalment is
    # interest-only (DBE construction phase), no principal is repaid.
    interest_only: bool = False


class Loan(BaseModel):
    id: str
    application_id: str
    borrower_name: str
    # Financed amount, ETB. RULE (Cycle 4, unified with the frontend):
    # this is requested_amount MINUS down_payment — what the borrower
    # actually borrows after their equity. The sizer scenarios and the
    # frontend's local booking flow use the same basis. LN-2004 is the
    # one exception: its ETB 900,000 predates application ZT-1002 (a
    # later top-up request) and is a historical principal.
    principal: float
    annual_rate_pct: float
    term_years: int
    start_date: str
    monthly_payment: float
    payments: list[Payment] = []
    watchlist: Watchlist = "Green"
    watch_reasons: list[str] = []
    notes: list[FollowUpNote] = []
    sector: str | None = None
    grace_years: int = 0
    disbursement_stage: str | None = None


class PaymentMarkRequest(BaseModel):
    payment_id: str
    status: PaymentStatus
    # Who marked the payment (recorded in the audit trail).
    actor: str = "Officer"
    note: str = ""


# Response envelopes
class ApplicationsResponse(BaseModel):
    applications: list[Application]


class ApplicationResponse(BaseModel):
    application: Application


class AppraisalsResponse(BaseModel):
    appraisals: list[Appraisal]


class AppraisalResponse(BaseModel):
    appraisal: Appraisal


class LoansResponse(BaseModel):
    loans: list[Loan]


class LoanResponse(BaseModel):
    loan: Loan


class ApplicationCreate(BaseModel):
    """Create a new application. Documents start incomplete; status is New."""

    applicant_name: str = Field(min_length=2)
    phone: str = ""
    email: str = ""
    monthly_income: float = Field(ge=0)
    requested_amount: float = Field(gt=0)
    down_payment: float = Field(ge=0, default=0)
    property_value: float = Field(gt=0)
    property_type: str = "Project site"
    location: str = ""
    term_years: int = Field(ge=1, le=20)
    annual_rate_pct: float = Field(ge=0, le=40)
    sector: str | None = None
    project_name: str | None = None
    grace_years: int = Field(ge=0, le=20, default=0)
    collateral: str | None = None
    milestones: list[str] = []
    # Optional loan product link (Cycle 12). Must exist when given
    # (validated in the router, 422 if unknown). The linked product's
    # max_ltv_pct is the LTV cap the decision warnings use.
    product_id: str | None = None


class LoanCreate(BaseModel):
    """Book a loan from an Approved application (top-up / new facility)."""

    application_id: str
    start_date: str | None = None


# --- Expansion: products, borrowers, sizer, alerts, users, settings, reports ---

class LoanProduct(BaseModel):
    id: str
    name: str
    description: str = ""
    min_rate_pct: float = 10
    max_rate_pct: float = 16
    max_ltv_pct: float = 80
    max_term_years: int = 20
    min_monthly_income: float = 15000
    max_amount: float = 5000000
    active: bool = True
    sector: str | None = None
    grace_years: int = 0
    equity_pct: float = 25

    @model_validator(mode="after")
    def _rates_ordered(self):
        # Also guards PATCH merges, which validate through this model.
        if self.min_rate_pct > self.max_rate_pct:
            raise ValueError("min_rate_pct must not exceed max_rate_pct")
        return self


class LoanProductCreate(BaseModel):
    id: str | None = None
    name: str = Field(min_length=2)
    description: str = ""
    # Bounds mirror the stored model (Cycle 5): create used to accept a
    # negative grace, negative equity, or min_rate above max_rate.
    min_rate_pct: float = Field(ge=0, le=100, default=10)
    max_rate_pct: float = Field(ge=0, le=100, default=16)
    max_ltv_pct: float = Field(ge=0, le=100, default=80)
    max_term_years: int = Field(ge=1, le=30, default=20)
    min_monthly_income: float = Field(ge=0, default=15000)
    max_amount: float = Field(gt=0, default=5000000)
    active: bool = True
    sector: str | None = None
    grace_years: int = Field(ge=0, le=30, default=0)
    equity_pct: float = Field(ge=0, le=100, default=25)

    @model_validator(mode="after")
    def _rates_ordered(self):
        if self.min_rate_pct > self.max_rate_pct:
            raise ValueError("min_rate_pct must not exceed max_rate_pct")
        return self


class LoanProductUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    # Same bounds as create (Cycle 5): a PATCH used to accept LTV 150%,
    # a negative max_amount, a 0-year term or negative equity.
    min_rate_pct: float | None = Field(default=None, ge=0, le=100)
    max_rate_pct: float | None = Field(default=None, ge=0, le=100)
    max_ltv_pct: float | None = Field(default=None, ge=0, le=100)
    max_term_years: int | None = Field(default=None, ge=1, le=30)
    min_monthly_income: float | None = Field(default=None, ge=0)
    max_amount: float | None = Field(default=None, gt=0)
    active: bool | None = None
    sector: str | None = None
    grace_years: int | None = Field(default=None, ge=0, le=30)
    equity_pct: float | None = Field(default=None, ge=0, le=100)


class RulesCheckRequest(BaseModel):
    # Optional since Cycle 16: the path param is the product being
    # checked. A body product_id, when present, must match it (the
    # router returns 422 on a mismatch); omitting it is fine.
    product_id: str | None = None
    loan_amount: float = Field(gt=0)
    property_value: float = Field(gt=0)
    term_years: int = Field(ge=1)
    monthly_income: float = Field(ge=0)
    annual_rate_pct: float = Field(ge=0)
    # Cycle 25: down payment and grace, both optional. The LTV and
    # affordability checks use the financed principal (loan minus down
    # payment) and the post-grace payment — the same basis the
    # decision warnings, the sizer and loan booking use. A down
    # payment above the amount finances nothing (floored at 0, like
    # the sizer); omitting both reproduces the old gross behaviour
    # for callers that never sent them.
    down_payment: float = Field(ge=0, default=0)
    grace_years: int = Field(ge=0, le=30, default=0)


class RulesCheckResponse(BaseModel):
    product_id: str
    passed: bool
    checks: list[dict]


class Borrower(BaseModel):
    id: str
    name: str
    phone: str = ""
    email: str = ""
    location: str = ""
    total_borrowed: float = 0
    active_loans: int = 0
    missed_payments: int = 0
    watchlist: Watchlist = "Green"
    joined_at: str = ""


class BorrowerCreate(BaseModel):
    id: str | None = None
    name: str = Field(min_length=2)
    phone: str = ""
    email: str = ""
    location: str = ""


class BorrowerUpdate(BaseModel):
    phone: str | None = None
    email: str | None = None
    location: str | None = None


class SizerRequest(BaseModel):
    principal: float = Field(ge=0)
    annual_rate_pct: float = Field(ge=0)
    years: int = Field(ge=1, le=30)
    extra_monthly_payment: float = Field(ge=0, default=0)
    # Grace period in whole years (DBE construction phase): these months
    # are interest-only, then the loan amortises over the remaining term.
    grace_years: int = Field(ge=0, le=30, default=0)


class SizerResponse(BaseModel):
    monthly_payment: float
    total_interest: float
    total_cost: float
    months: int
    first_month_interest: float
    grace_months: int = 0
    grace_interest_only: float = 0.0


class SizerScenario(BaseModel):
    id: str
    label: str
    amount: float
    down_payment: float = 0
    rate: float
    years: int
    extra: float = 0
    # Grace period in whole years (DBE construction phase): the first
    # grace_years * 12 months are interest-only, then the loan amortises
    # over the remaining term. Cycle 6: previously the stored scenarios
    # had no grace field, so they were no-grace by definition while the
    # live sizer was grace-aware. Defaults to 0, so rows saved before
    # Cycle 6 (which carry no grace_years key) still read back as
    # no-grace — the stored monthly_payment is unchanged.
    grace_years: int = Field(ge=0, le=30, default=0)
    monthly_payment: float


class SizerScenarioCreate(BaseModel):
    label: str = Field(min_length=2)
    amount: float = Field(gt=0)
    down_payment: float = Field(ge=0, default=0)
    rate: float = Field(ge=0)
    years: int = Field(ge=1, le=30)
    extra: float = Field(ge=0, default=0)
    grace_years: int = Field(ge=0, le=30, default=0)


class AlertItem(BaseModel):
    id: str
    loan_id: str
    borrower_name: str
    severity: Literal["High", "Medium", "Low"] = "Medium"
    message: str
    created_at: str
    acknowledged: bool = False


class NotificationItem(BaseModel):
    id: str
    title: str
    body: str = ""
    created_at: str
    read: bool = False
    href: str = ""


class FollowUp(BaseModel):
    id: str
    loan_id: str | None = None
    application_id: str | None = None
    text: str
    next_action: str = ""
    created_at: str
    author: str = "Officer"
    done: bool = False


class FollowUpCreate(BaseModel):
    loan_id: str | None = None
    application_id: str | None = None
    text: str = Field(min_length=3)
    # Empty allowed for free-form notes; ownership flows (alerts / Red
    # loans) send a real next_action from the MVP UI.
    next_action: str = Field(default="", max_length=500)
    author: str = "Officer"

    @model_validator(mode="after")
    def _has_target(self):
        # A follow-up with neither a loan nor an application is orphaned:
        # it shows up in no loan book and no application timeline.
        if not self.loan_id and not self.application_id:
            raise ValueError("a follow-up needs a loan_id or an application_id")
        return self


class DemoUser(BaseModel):
    id: str
    name: str
    email: str
    role: Role
    active: bool = True


class UserRecord(DemoUser):
    """Stored user including password hash. Never return this on public APIs."""

    password_hash: str = ""


class FundSettings(BaseModel):
    # Bounds mirror the product/appraisal bounds added in Cycle 5:
    # PUT /api/settings used to accept max_ltv_pct=150 or usd_rate=-5
    # with 200 (found by the Cycle 9 live E2E). An LTV cap above 100%
    # or a negative exchange rate is nonsense the API must reject with
    # 422, not persist as the fund's operating settings.
    max_ltv_pct: float = Field(ge=0, le=100, default=80)
    max_term_years: int = Field(ge=1, le=30, default=20)
    min_monthly_income: float = Field(ge=0, default=15000)
    max_affordability_pct: float = Field(ge=0, le=100, default=50)
    default_rate_pct: float = Field(ge=0, le=100, default=12)
    usd_rate: float = Field(gt=0, default=162)
    company_name: str = "Zulu Fund"


class ReportItem(BaseModel):
    id: str
    title: str
    period: str
    total_applications: int = 0
    approved: int = 0
    total_disbursed: float = 0
    missed_payments: int = 0
    at_risk_loans: int = 0


class LoginRequest(BaseModel):
    email: str
    password: str = Field(min_length=1)


class RegisterRequest(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    email: str
    password: str = Field(min_length=8, max_length=128)


class LoginResponse(BaseModel):
    token: str
    user: DemoUser
    demo: bool = True
    provider: str = "password"


class DashboardStats(BaseModel):
    applications_waiting: int
    decisions_ready: int
    appraisals_pending: int
    loans_at_risk: int
    total_loans: int
    portfolio_etb: float
    missed_payments: int
    due_today: int


# --- Cycle 1: audit trail + disbursement milestones + risk scoring ---

class AuditEntry(BaseModel):
    """One immutable audit-trail record: who did what, to which entity, when.

    Append-only: the API never updates or deletes entries. In production
    this maps to an append-only table (PostgreSQL) with the actor taken
    from the authenticated session instead of a request field.
    """

    id: str
    created_at: str
    actor: str
    action: str
    entity_type: str  # application | appraisal | loan | payment | milestone
    entity_id: str
    note: str = ""
    details: str = ""


MilestoneStatus = Literal["Pending", "Verified", "Disbursed", "Rejected"]


class DisbursementMilestone(BaseModel):
    """One staged-disbursement tranche of a DBE project loan.

    DBE project finance is released in tranches against verified project
    milestones (e.g. machinery delivered, construction stage complete).
    A tranche moves Pending -> Verified (officer checks the evidence) ->
    Disbursed (money released). Rejected is terminal. The sum of all
    non-rejected tranches for a loan may never exceed the loan principal.
    """

    id: str
    loan_id: str
    title: str
    amount_etb: float
    due_date: str | None = None
    status: MilestoneStatus = "Pending"
    verified_by: str | None = None
    verified_at: str | None = None
    disbursed_at: str | None = None
    note: str = ""
    created_at: str


class MilestoneCreate(BaseModel):
    title: str = Field(min_length=2)
    amount_etb: float = Field(gt=0)
    due_date: str | None = None
    note: str = ""
    # Who added the tranche (recorded in the audit trail).
    actor: str = "Officer"


class MilestoneVerifyRequest(BaseModel):
    verified_by: str = Field(min_length=2)
    note: str = ""


class MilestoneActionRequest(BaseModel):
    actor: str = "Officer"
    note: str = ""


class RiskScoreComponent(BaseModel):
    rule: str
    value: int
    points: int


class ScheduleRow(BaseModel):
    """One month of a grace-aware amortisation schedule: the interest-only
    grace months come first (``interest_only`` true, no principal repaid),
    then the amortising months. Mirrors the frontend's ``AmortisationRow``
    in src/lib/loan-math.ts, plus the due date."""

    month: int
    due_date: str
    payment: float
    principal: float
    interest: float
    balance: float
    interest_only: bool = False


class ScheduleTotals(BaseModel):
    total_paid: float
    total_interest: float
    months: int


class LoanScheduleResponse(BaseModel):
    """Full grace-aware schedule for one loan (GET /api/loans/{id}/schedule).

    ``schedule`` is the authoritative month-by-month view the loan book
    should render: grace months show the interest-only amount, not the
    post-grace payment. ``payments`` is the stored simplified
    first-6-months instalment list, kept for compatibility."""

    loan_id: str
    borrower_name: str
    principal: float
    annual_rate_pct: float
    term_years: int
    start_date: str
    grace_years: int = 0
    grace_months: int = 0
    monthly_payment: float
    grace_interest_only: float = 0.0
    schedule: list[ScheduleRow]
    totals: ScheduleTotals
    payments: list[Payment] = []
    disbursement_stage: str | None = None


class RiskScoreResponse(BaseModel):
    loan_id: str
    borrower_name: str
    watchlist: Watchlist
    risk_score: int
    level: Literal["High", "Medium", "Low"]
    reasons: list[str]
    components: list[RiskScoreComponent]
    missed_count: int
    past_due_count: int
    scoring_version: str
