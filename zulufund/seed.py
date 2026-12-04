"""DEMO SEED DATA — fictional people, fictional amounts, demo only.

Mirrors the frontend demo data in src/lib/data.ts so the FastAPI backend
and the frontend fallback show the same demo portfolio. No real people,
no real applications, no real property or payment data.
"""

from __future__ import annotations

from .schemas import Appraisal, Application, ComparableSale, DocumentItem, FollowUpNote, Loan, Payment


def _docs(complete: set[str]) -> list[DocumentItem]:
    labels = [
        ("id", "Promoter ID & business registration"),
        ("income", "Feasibility study & business plan"),
        ("bank", "Financial projections (3 years) & bank statements"),
        ("title", "Collateral documents (title / machinery)"),
        ("photo", "Environmental & Social Impact Assessment (ESIA)"),
    ]
    return [DocumentItem(id=i, label=l, required=True, complete=i in complete) for i, l in labels]


def _monthly_payment(principal: float, annual_rate_pct: float, years: int,
                     grace_years: int = 0) -> float:
    """Post-grace amortising payment, mirroring the frontend's
    ``amortisingPayment`` in src/lib/loan-math.ts: the loan amortises over
    the term left after the grace period, so the payment is higher than the
    no-grace payment over the full term. Falls back to the full term when
    the grace covers the whole term."""
    amort_years = max(0, years - max(0, grace_years))
    if amort_years <= 0:
        amort_years = years
    n = amort_years * 12
    if annual_rate_pct == 0:
        return principal / n
    r = annual_rate_pct / 12 / 100
    f = (1 + r) ** n
    return principal * r * f / (f - 1)


def _payments(loan_id: str, principal: float, rate: float, years: int,
              start: str, statuses: list[str], grace_years: int = 0) -> list[Payment]:
    """Seeded first-6-months payment rows, mirroring the frontend's
    ``loanPayments`` in src/lib/data.ts and ``create_loan`` in store.py:
    grace months are interest-only (amount = principal x monthly rate,
    flagged ``interest_only``) — never the post-grace amortising amount.
    Only once the grace window ends does a row carry the post-grace
    payment. Amounts are whole ETB (JS Math.round parity: int(x + 0.5)),
    and due dates keep the start day of month, clamped to the days in
    the target month. All four demo loans have a 1-year grace period,
    so all six seeded rows of each loan are interest-only; the loan's
    ``monthly_payment`` stays the post-grace figure."""
    import calendar
    import datetime
    post_grace_amount = int(_monthly_payment(principal, rate, years, grace_years) + 0.5)
    interest_only_amount = int(principal * rate / 12 / 100 + 0.5)
    grace_months = min(max(0, round(grace_years * 12)), len(statuses))
    y, m, d = (int(p) for p in start.split("-"))
    out: list[Payment] = []
    for i, status in enumerate(statuses):
        month = m + i
        yy, mm = y + (month - 1) // 12, (month - 1) % 12 + 1
        # Keep the start day of month (frontend preserves it); clamp to the
        # days in the target month (e.g. a 31st start -> 30th in April).
        dd = min(d, calendar.monthrange(yy, mm)[1])
        due = datetime.date(yy, mm, dd).isoformat()
        is_grace = i < grace_months
        out.append(Payment(id=f"{loan_id}-P{i + 1}", due_date=due,
                           amount=interest_only_amount if is_grace else post_grace_amount,
                           status=status, paid_date=due if status == "Paid" else None,
                           interest_only=is_grace))
    return out


SEED_APPLICATIONS: list[Application] = [
    # Product links (Cycle 12): an application links to a product only
    # where its sector names exactly one product and the term fits
    # that product's max_term_years. PRD-WORKING is short-term working
    # capital (max 2 years) and PRD-IDEA is inactive innovation, so
    # neither matches any fixed-asset application here.
    #   ZT-1001 Agro-processing, 15y -> PRD-PROJECT (only product naming
    #     agro-processing with a term >= 15y; PRD-SME caps at 10y).
    #   ZT-1002 Manufacturing, 12y -> PRD-PROJECT (only product with a
    #     term >= 12y; PRD-SME caps at 10y).
    #   ZT-1003 Commercial agriculture, 10y -> UNLINKED: the sector
    #     name points to PRD-PROJECT, but PRD-SME is a live alternative
    #     (term 10y fits, equity 20% meets its 20% minimum exactly vs
    #     PRD-PROJECT's 25%), and the application's own note flags the
    #     SME/lease channel as unconfirmed. Do not force the link.
    #   ZT-1004 Agro-processing, 20y -> PRD-PROJECT (only product with
    #     a 20-year max term).
    #   ZT-1005 Manufacturing (SME), bakery equipment lease, 7y ->
    #     PRD-LEASE: the note cites the lease product's limits (max 7
    #     years, 15% equity minimum), and its 15.5% equity only clears
    #     PRD-LEASE's 15% (PRD-SME needs 20%, PRD-PROJECT 25%).
    #   ZT-1006 Manufacturing, 15y -> PRD-PROJECT (only product with a
    #     term >= 15y).
    Application(id="ZT-1001", applicant_name="Abebe Tesfaye", phone="+251 911 000 101",
                email="abebe.demo@example.et", monthly_income=85000, requested_amount=1200000,
                down_payment=300000, property_value=1500000, property_type="Agro-processing — teff flour mill",
                location="Bole, Addis Ababa",
                sector="Agro-processing", project_name="Abebe Flour Mill — teff processing", grace_years=1, collateral="Mill machinery + site lease", milestones=["Site prepared", "Machinery installed", "Production started"], term_years=15, annual_rate_pct=12,
                status="Ready to decide", created_at="2026-11-20", product_id="PRD-PROJECT",
                documents=_docs({"id", "income", "bank", "title", "photo"}),
                notes=[FollowUpNote(id="n-1001-1",
                    text="Repeat borrower: already repaying loan LN-2002 in good standing apart from one delayed payment. This is a top-up request for a second project line.",
                    nextAction="Check LN-2002 payment history before deciding.",
                    created_at="2026-11-28", author="Officer")],
                appraisal_id="APR-01"),
    Application(id="ZT-1002", applicant_name="Hanna Girma", phone="+251 922 000 102",
                email="hanna.demo@example.et", monthly_income=62000, requested_amount=880000,
                down_payment=220000, property_value=1100000, property_type="Manufacturing — garment workshop",
                location="CMC, Addis Ababa",
                sector="Manufacturing", project_name="Hanna Garment Workshop", grace_years=1, collateral="Sewing machinery + workshop lease", milestones=["Workshop fitted", "Machinery installed", "First orders delivered"], term_years=12, annual_rate_pct=12,
                status="Missing docs", created_at="2026-11-28", product_id="PRD-PROJECT",
                documents=_docs({"id", "income"}),
                notes=[FollowUpNote(id="n-1002-0",
                    text="Repeat borrower: already repaying loan LN-2004, which is on the Red watchlist. Treat this new request with extra care.",
                    nextAction="Review LN-2004 early-warning notes before any decision.",
                    created_at="2026-11-29", author="Officer"),
                       FollowUpNote(id="n-1002-1", text="Waiting on financial projections and collateral documents.",
                                    nextAction="Call applicant on Monday to chase documents.",
                                    created_at="2026-12-01", author="Officer")],
                appraisal_id="APR-02"),
    Application(id="ZT-1003", applicant_name="Dawit Alemu", phone="+251 933 000 103",
                email="dawit.demo@example.et", monthly_income=45000, requested_amount=720000,
                down_payment=180000, property_value=900000, property_type="Commercial agriculture — irrigated wheat farm",
                location="Adama, Oromia",
                sector="Commercial agriculture", project_name="Dawit Irrigated Wheat Farm", grace_years=2, collateral="Farm land lease + irrigation equipment", milestones=["Land prepared", "Irrigation installed", "First harvest"], term_years=10, annual_rate_pct=13,
                status="New", created_at="2026-12-02", documents=_docs({"id"}),
                notes=[FollowUpNote(id="n-1003-1",
                    text="Equity is 20% of project cost (ETB 180,000 of ETB 900,000). Note: DBE's credit policy guide sets a minimum equity capital of ETB 7.5 million for large-scale irrigable / rain-fed farms, so this farm is below that threshold — confirm the right channel (SME / lease) before appraisal.",
                    nextAction="Check with the branch whether this goes through the SME/lease channel.",
                    created_at="2026-12-03", author="Officer")]),
    Application(id="ZT-1004", applicant_name="Selam Bekele", phone="+251 944 000 104",
                email="selam.demo@example.et", monthly_income=120000, requested_amount=2000000,
                down_payment=600000, property_value=2600000, property_type="Agro-processing — edible oil plant",
                location="Piassa, Addis Ababa",
                sector="Agro-processing", project_name="Selam Edible Oil Plant", grace_years=1, collateral="Processing plant + warehouse receipts", milestones=["Plant built", "Machinery commissioned", "Production started"], term_years=20, annual_rate_pct=11,
                status="Ready to decide", created_at="2026-11-15", product_id="PRD-PROJECT",
                documents=_docs({"id", "income", "bank", "title", "photo"}),
                notes=[FollowUpNote(id="n-1004-1",
                    text="Repeat borrower: already repaying loan LN-2003 with no missed payments. This is a top-up request for plant expansion.",
                    nextAction="Confirm shop income covers both loans.",
                    created_at="2026-11-20", author="Officer")],
                appraisal_id="APR-03"),
    Application(id="ZT-1005", applicant_name="Yonas Haile", phone="+251 955 000 105",
                email="yonas.demo@example.et", monthly_income=38000, requested_amount=490000,
                down_payment=90000, property_value=580000, property_type="SME lease — bakery equipment",
                location="Hawassa, Sidama",
                sector="Manufacturing (SME)", project_name="Yonas Bakery — equipment lease", grace_years=0, collateral="Leased bakery equipment", milestones=["Equipment delivered", "Bakery opened"], term_years=7, annual_rate_pct=13,
                status="New", created_at="2026-12-03", documents=_docs(set()), product_id="PRD-LEASE",
                notes=[FollowUpNote(id="n-1005-1",
                    text="Bakery equipment lease: 7-year term and 13% rate sit inside the demo lease product limits (max 7 years) and the equity share is 15.5% of project cost, above the 15% lease minimum. Rates set by DBE policy and confirmed with DBE at immersion (the demo uses illustrative rates only).",
                    nextAction="Collect the five required documents before appraisal.",
                    created_at="2026-12-03", author="Officer")]),
    Application(id="ZT-1006", applicant_name="Meron Tadesse", phone="+251 966 000 106",
                email="meron.demo@example.et", monthly_income=95000, requested_amount=1500000,
                down_payment=400000, property_value=1900000, property_type="Manufacturing — metal works",
                location="Bahir Dar, Amhara",
                sector="Manufacturing", project_name="Meron Metal Works", grace_years=1, collateral="Workshop + machinery", milestones=["Workshop built", "Machinery installed", "Production started"], term_years=15, annual_rate_pct=12,
                status="Decided", created_at="2026-11-10", product_id="PRD-PROJECT",
                decision={"outcome": "Approved",
                          "note": "All documents complete, LTV within limit, appraisal supports value.",
                          "decided_at": "2026-11-25", "decided_by": "Officer"},
                documents=_docs({"id", "income", "bank", "title", "photo"}), notes=[]),
]

SEED_APPRAISALS: list[Appraisal] = [
    Appraisal(id="APR-01", application_id="ZT-1001", property_type="Agro-processing plant",
              location="Bole, Addis Ababa", size_sqm=180, condition="Good",
              comparables=[
                  ComparableSale(id="c1", address="Bole, Mill A (demo)", sale_date="2026-08-15", price=1480000, distance_km=0.8),
                  ComparableSale(id="c2", address="Bole, Mill B (demo)", sale_date="2026-09-02", price=1520000, distance_km=1.4),
                  ComparableSale(id="c3", address="Bole, Mill C (demo)", sale_date="2026-10-10", price=1460000, distance_km=2.1)],
              estimated_value=1500000, basis="Comparable sales (3 recent sales nearby)",
              valuation_date="2026-11-28", confidence="High", status="Done"),
    Appraisal(id="APR-02", application_id="ZT-1002", property_type="Garment workshop",
              location="CMC, Addis Ababa", size_sqm=95, condition="Good",
              comparables=[
                  ComparableSale(id="c4", address="CMC, Workshop A (demo)", sale_date="2026-07-20", price=1050000, distance_km=0.5),
                  ComparableSale(id="c5", address="CMC, Workshop B (demo)", sale_date="2026-03-05", price=980000, distance_km=1.1)],
              estimated_value=1100000, basis="Comparable sales (2 sales; one older than 6 months)",
              valuation_date="2026-11-30", confidence="Medium", status="In progress"),
    Appraisal(id="APR-03", application_id="ZT-1004", property_type="Edible oil plant",
              location="Piassa, Addis Ababa", size_sqm=120, condition="Fair",
              comparables=[
                  ComparableSale(id="c6", address="Piassa, Plant A (demo)", sale_date="2026-09-18", price=2550000, distance_km=0.3),
                  ComparableSale(id="c7", address="Piassa, Plant B (demo)", sale_date="2026-10-01", price=2620000, distance_km=0.9)],
              estimated_value=2600000, basis="Comparable sales (2 recent sales nearby)",
              valuation_date="2026-11-22", confidence="High", status="Done"),
]

SEED_LOANS: list[Loan] = [
    # Financed principals (Cycle 4): requested_amount minus down
    # payment, the same rule create_loan and the sizer use. LN-2001
    # 1,500,000 − 400,000 = 1,100,000; LN-2002 1,200,000 − 300,000 =
    # 900,000; LN-2003 2,000,000 − 600,000 = 1,400,000. LN-2004 keeps
    # its historical ETB 900,000 (see below).
    Loan(id="LN-2001", application_id="ZT-1006", borrower_name="Meron Tadesse",
         principal=1100000, annual_rate_pct=12, term_years=15, start_date="2026-11-25",
         monthly_payment=round(_monthly_payment(1100000, 12, 15, 1)),
         payments=_payments("LN-2001", 1100000, 12, 15, "2026-11-25",
                            ["Paid", "Due", "Upcoming", "Upcoming", "Upcoming", "Upcoming"], 1),
         watchlist="Green", watch_reasons=[], notes=[],
         sector="Manufacturing", grace_years=1,
         disbursement_stage="Tranche 1 of 3 disbursed (1 verified, 1 pending) — ETB 600,000 of ETB 1,100,000"),
    Loan(id="LN-2002", application_id="ZT-1001", borrower_name="Abebe Tesfaye",
         principal=900000, annual_rate_pct=12, term_years=15, start_date="2026-10-01",
         monthly_payment=round(_monthly_payment(900000, 12, 15, 1)),
         payments=_payments("LN-2002", 900000, 12, 15, "2026-10-01",
                            ["Paid", "Missed", "Due", "Upcoming", "Upcoming", "Upcoming"], 1),
         watchlist="Amber", watch_reasons=["One missed payment (Nov 2026)"],
         sector="Agro-processing", grace_years=1,
         disbursement_stage="Stage 2 of 3 — machinery delivered",
         notes=[FollowUpNote(id="n-2002-1",
                             text="Borrower says salary was delayed; promised to catch up this month.",
                             nextAction="Call again in 7 days if still unpaid.",
                             created_at="2026-12-01", author="Officer")]),
    Loan(id="LN-2003", application_id="ZT-1004", borrower_name="Selam Bekele",
         principal=1400000, annual_rate_pct=11, term_years=20, start_date="2026-09-01",
         monthly_payment=round(_monthly_payment(1400000, 11, 20, 1)),
         payments=_payments("LN-2003", 1400000, 11, 20, "2026-09-01",
                            ["Paid", "Paid", "Paid", "Due", "Upcoming", "Upcoming"], 1),
         watchlist="Green", watch_reasons=[], notes=[],
         sector="Agro-processing", grace_years=1,
         disbursement_stage="Stage 3 of 3 — fully disbursed, in production"),
    # LN-2004's ETB 900,000 predates its application ZT-1002 (requested
    # ETB 880,000, a later top-up request): it is a historical
    # principal, not requested − down payment — do not re-derive it.
    Loan(id="LN-2004", application_id="ZT-1002", borrower_name="Hanna Girma",
         principal=900000, annual_rate_pct=12, term_years=12, start_date="2026-08-01",
         monthly_payment=round(_monthly_payment(900000, 12, 12, 1)),
         payments=_payments("LN-2004", 900000, 12, 12, "2026-08-01",
                            ["Paid", "Missed", "Missed", "Due", "Upcoming", "Upcoming"], 1),
         watchlist="Red",
         sector="Manufacturing", grace_years=1,
         disbursement_stage="Stage 2 of 3 — machinery delivered, production delayed",
         watch_reasons=["Two missed payments",
                        "Income drop entered manually — borrower reports reduced hours",
                        "Production delayed — machinery delivered, first orders not yet delivered"],
         notes=[FollowUpNote(id="n-2004-1",
                             text="Income drop reported. Needs a repayment conversation before next due date.",
                             nextAction="Schedule a call this week; discuss a revised plan.",
                             created_at="2026-12-02", author="Officer")]),
]


# --- Expansion seed data (fictional demo data) ---
from .schemas import (
    AlertItem as _Alert, Borrower as _Borrower, UserRecord as _User,
    FollowUp as _FollowUp, FundSettings as _Settings, LoanProduct as _Product,
    NotificationItem as _Notif, ReportItem as _Report, SizerScenario as _Scenario,
)
from .security import demo_password_hash as _demo_hash

SEED_PRODUCTS: list[_Product] = [
    _Product(id="PRD-PROJECT", name="Project / Investment Loan", description="Long-term finance for fixed assets — land, civil works, plant and machinery — in DBE priority sectors. Disbursed in stages against project milestones, with a grace period during construction.",
             min_rate_pct=7, max_rate_pct=13, max_ltv_pct=80, max_term_years=20, min_monthly_income=15000, max_amount=50000000, active=True, sector="Manufacturing, agro-processing, commercial agriculture, mining", grace_years=3, equity_pct=25),
    _Product(id="PRD-WORKING", name="Working Capital Loan", description="Short-term revolving finance for day-to-day operations of DBE-financed projects — raw materials, wages and running costs.",
             min_rate_pct=7, max_rate_pct=13, max_ltv_pct=70, max_term_years=2, min_monthly_income=15000, max_amount=5000000, active=True, sector="All DBE priority sectors", grace_years=0, equity_pct=20),
    _Product(id="PRD-SME", name="SME Loan", description="Medium-term finance for small and medium enterprises, including lease financing for equipment. Reduced collateral where a guarantee backs the loan.",
             min_rate_pct=9, max_rate_pct=13, max_ltv_pct=80, max_term_years=10, min_monthly_income=12000, max_amount=5000000, active=True, sector="SMEs in priority sectors", grace_years=1, equity_pct=20),
    _Product(id="PRD-LEASE", name="Lease Financing", description="DBE procures equipment on the project's behalf; the project pays lease fees and takes ownership at the end of the term.",
             min_rate_pct=9, max_rate_pct=13, max_ltv_pct=85, max_term_years=7, min_monthly_income=12000, max_amount=3000000, active=True, sector="SMEs — machinery and equipment", grace_years=0, equity_pct=15),
    _Product(id="PRD-IDEA", name="Idea Financing", description="Finance for innovative Ethiopian startups holding an intellectual-property certificate, where the idea itself is part of the security.",
             min_rate_pct=7, max_rate_pct=12, max_ltv_pct=70, max_term_years=10, min_monthly_income=10000, max_amount=2000000, active=False, sector="Innovation / technology", grace_years=2, equity_pct=20),
]

SEED_BORROWERS: list[_Borrower] = [
    _Borrower(id="BR-01", name="Meron Tadesse", phone="+251 966 000 106", email="meron.demo@example.et", location="Bahir Dar, Amhara", total_borrowed=1100000, active_loans=1, missed_payments=0, watchlist="Green", joined_at="2026-11-25"),
    _Borrower(id="BR-02", name="Abebe Tesfaye", phone="+251 911 000 101", email="abebe.demo@example.et", location="Bole, Addis Ababa", total_borrowed=900000, active_loans=1, missed_payments=1, watchlist="Amber", joined_at="2026-10-01"),
    _Borrower(id="BR-03", name="Selam Bekele", phone="+251 944 000 104", email="selam.demo@example.et", location="Piassa, Addis Ababa", total_borrowed=1400000, active_loans=1, missed_payments=0, watchlist="Green", joined_at="2026-09-01"),
    _Borrower(id="BR-04", name="Hanna Girma", phone="+251 922 000 102", email="hanna.demo@example.et", location="CMC, Addis Ababa", total_borrowed=900000, active_loans=1, missed_payments=2, watchlist="Red", joined_at="2026-08-01"),
    _Borrower(id="BR-05", name="Dawit Alemu", phone="+251 933 000 103", email="dawit.demo@example.et", location="Adama, Oromia", total_borrowed=0, active_loans=0, missed_payments=0, watchlist="Green", joined_at="2026-12-02"),
    _Borrower(id="BR-06", name="Yonas Haile", phone="+251 955 000 105", email="yonas.demo@example.et", location="Hawassa, Sidama", total_borrowed=0, active_loans=0, missed_payments=0, watchlist="Green", joined_at="2026-12-03"),
]

SEED_ALERTS: list[_Alert] = [
    _Alert(id="AL-01", loan_id="LN-2004", borrower_name="Hanna Girma", severity="High", message="Two missed payments — loan is Red. Income drop reported; schedule a repayment conversation.", created_at="2026-12-02", acknowledged=False),
    _Alert(id="AL-02", loan_id="LN-2002", borrower_name="Abebe Tesfaye", severity="Medium", message="One missed payment (Nov 2026). Borrower says salary was delayed.", created_at="2026-12-01", acknowledged=False),
    _Alert(id="AL-03", loan_id="LN-2004", borrower_name="Hanna Girma", severity="Medium", message="Production delayed on LN-2004 — machinery delivered but first orders not yet delivered; check progress at next visit.", created_at="2026-12-02", acknowledged=True),
    _Alert(id="AL-04", loan_id="LN-2001", borrower_name="Meron Tadesse", severity="Low", message="Next payment due soon — routine reminder.", created_at="2026-12-03", acknowledged=False),
]

SEED_NOTIFICATIONS: list[_Notif] = [
    _Notif(id="NT-01", title="Decision ready: Abebe Tesfaye", body="ZT-1001 has complete documents and a Done appraisal.", created_at="2026-12-03", read=False, href="/applications/ZT-1001"),
    _Notif(id="NT-02", title="Payment missed: Hanna Girma", body="LN-2004 missed a second payment and moved to Red.", created_at="2026-12-02", read=False, href="/loans/LN-2004"),
    _Notif(id="NT-03", title="Appraisal in progress: Hanna Girma", body="APR-02 has a stale comparable sale from March 2026.", created_at="2026-11-30", read=True, href="/appraisals/APR-02"),
    _Notif(id="NT-04", title="New application: Yonas Haile", body="ZT-1005 arrived on 2026-12-03 with no documents yet.", created_at="2026-12-03", read=True, href="/applications/ZT-1005"),
]

_PWD = _demo_hash()
SEED_USERS: list[_User] = [
    _User(id="USR-01", name="Sara Bekele", email="officer.demo@zulufund.et", role="Officer", active=True, password_hash=_PWD),
    _User(id="USR-02", name="Daniel Mekonnen", email="appraiser.demo@zulufund.et", role="Appraiser", active=True, password_hash=_PWD),
    _User(id="USR-03", name="Abebe Tesfaye", email="borrower.demo@zulufund.et", role="Borrower", active=True, password_hash=_PWD),
    _User(id="USR-04", name="Helen Assefa", email="admin.demo@zulufund.et", role="Officer", active=True, password_hash=_PWD),
    _User(id="USR-05", name="Yonas Kebede", email="credit.demo@zulufund.et", role="Officer", active=True, password_hash=_PWD),
]

SEED_REPORTS: list[_Report] = [
    # total_disbursed is the sum of the FINANCED principals booked in
    # the period (Cycle 4): Nov = LN-2001 ETB 1,100,000; Oct = LN-2002
    # ETB 900,000; Q4 = 1,100,000 + 900,000 + 1,400,000 (LN-2003).
    # It is booked principal, not cash actually disbursed — LN-2001,
    # for example, has only its first tranche out so far.
    _Report(id="RPT-NOV", title="Monthly lending report — November 2026", period="2026-11", total_applications=4, approved=1, total_disbursed=1100000, missed_payments=1, at_risk_loans=2),
    _Report(id="RPT-OCT", title="Monthly lending report — October 2026", period="2026-10", total_applications=0, approved=0, total_disbursed=900000, missed_payments=1, at_risk_loans=1),
    _Report(id="RPT-Q4", title="Quarterly portfolio report — Q4 2026 (to date)", period="2026-Q4", total_applications=6, approved=1, total_disbursed=3400000, missed_payments=3, at_risk_loans=2),
]

SEED_FOLLOWUPS: list[_FollowUp] = [
    _FollowUp(id="FU-01", loan_id="LN-2004", text="Income drop reported. Needs a repayment conversation before next due date.", next_action="Schedule a call this week; discuss a revised plan.", created_at="2026-12-02", author="Officer", done=False),
    _FollowUp(id="FU-02", loan_id="LN-2002", text="Borrower says salary was delayed; promised to catch up this month.", next_action="Call again in 7 days if still unpaid.", created_at="2026-12-01", author="Officer", done=False),
    _FollowUp(id="FU-03", application_id="ZT-1002", text="Waiting on financial projections and collateral documents.", next_action="Call applicant on Monday to chase documents.", created_at="2026-12-01", author="Officer", done=False),
]

SEED_SETTINGS = _Settings(max_ltv_pct=80, max_term_years=20, min_monthly_income=15000,
                          max_affordability_pct=50, default_rate_pct=12, usd_rate=162, company_name="Zulu Fund")

SEED_SCENARIOS: list[_Scenario] = [
    # Monthly payment is on the financed amount (amount - down_payment),
    # the same basis POST /api/sizer/scenarios uses: 900,000 @ 12% 15y.
    # Both seeded scenarios are no-grace by definition (grace_years=0,
    # Cycle 6): their stored payments are the no-grace post-grace
    # payments, and re-running the live sizer with grace_years=0
    # reproduces them exactly. A grace scenario must be saved
    # explicitly with grace_years > 0.
    _Scenario(id="SC-01", label="Abebe — current ask", amount=1200000, down_payment=300000, rate=12, years=15, extra=0, grace_years=0, monthly_payment=10801.51),
    _Scenario(id="SC-02", label="Abebe — 10 years", amount=1200000, down_payment=300000, rate=12, years=10, extra=0, grace_years=0, monthly_payment=12912.39),
]


# --- Cycle 1 seed data: audit trail + disbursement milestones ---
# Audit entries mirror events already recorded in the seed data above
# (ZT-1006's decision, the four loan bookings) — nothing invented.
from .schemas import AuditEntry as _Audit, DisbursementMilestone as _Milestone

SEED_AUDIT: list[_Audit] = [
    _Audit(id="AUD-SEED-01", created_at="2026-11-25", actor="Officer",
           action="Decision: Approved", entity_type="application", entity_id="ZT-1006",
           note="All documents complete, LTV within limit, appraisal supports value."),
    _Audit(id="AUD-SEED-02", created_at="2026-11-25", actor="Officer",
           action="Loan booked", entity_type="loan", entity_id="LN-2001",
           note="Booked from approved application ZT-1006, principal ETB 1,100,000."),
    _Audit(id="AUD-SEED-03", created_at="2026-10-01", actor="Officer",
           action="Loan booked", entity_type="loan", entity_id="LN-2002",
           note="Booked from approved application ZT-1001, principal ETB 900,000."),
    _Audit(id="AUD-SEED-04", created_at="2026-09-01", actor="Officer",
           action="Loan booked", entity_type="loan", entity_id="LN-2003",
           note="Booked from approved application ZT-1004, principal ETB 1,400,000."),
    _Audit(id="AUD-SEED-05", created_at="2026-08-01", actor="Officer",
           action="Loan booked", entity_type="loan", entity_id="LN-2004",
           note="Booked from approved application ZT-1002, principal ETB 900,000."),
]

# LN-2001 (ETB 1,100,000 financed) disburses in three tranches that sum
# exactly to the principal: one disbursed, one verified, one still
# pending. Rescaled in Cycle 4 from 600k + 500k + 400k = 1,500,000
# (the old gross principal) to 600k + 300k + 200k = 1,100,000 — the
# old tranches would have violated the tranches ≤ principal cap.
SEED_MILESTONES: list[_Milestone] = [
    _Milestone(id="MS-2001-1", loan_id="LN-2001", title="Machinery delivery — metal press",
               amount_etb=600000, due_date="2026-11-20", status="Disbursed",
               verified_by="Officer", verified_at="2026-11-24", disbursed_at="2026-11-25",
               note="Delivery note checked against supplier invoice.", created_at="2026-11-10"),
    _Milestone(id="MS-2001-2", loan_id="LN-2001", title="Workshop fit-out",
               amount_etb=300000, due_date="2026-12-15", status="Verified",
               verified_by="Officer", verified_at="2026-12-01",
               note="Site visit confirmed fit-out complete.", created_at="2026-11-10"),
    _Milestone(id="MS-2001-3", loan_id="LN-2001", title="Working capital tranche",
               amount_etb=200000, due_date="2027-01-15", status="Pending",
               note="Releases once the first production batch is sold.", created_at="2026-11-10"),
]
