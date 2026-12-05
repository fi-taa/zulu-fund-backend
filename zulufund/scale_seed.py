"""Bulk fictional portfolio for capacity demos.

Enabled with ``ZULU_FUND_SCALE_SEED=<n>`` (e.g. 12000). Base narrative seed
(ZT-1001…) stays intact; scale rows use ZT-2xxx / APR-2xxx / LN-3xxx ids.

Each index creates one application, appraisal, loan, borrower, and alert
so every collection gets the same count (n > 10k for capacity demos).
Deterministic (rng seed 42) so restarts look the same.
"""

from __future__ import annotations

import datetime
import random

from .schemas import (
    AlertItem,
    Appraisal,
    Application,
    Borrower,
    ComparableSale,
    Decision,
    FollowUpNote,
    Loan,
)
from .seed import _docs, _monthly_payment, _payments

FIRST = (
    "Abebe", "Hanna", "Dawit", "Selam", "Yonas", "Meron", "Tigist", "Kalkidan",
    "Bereket", "Liya", "Samuel", "Hiwot", "Kidist", "Nahom", "Rahel", "Elias",
    "Bethlehem", "Fikadu", "Marta", "Getachew", "Saron", "Daniel", "Frehiwot",
    "Mikias", "Senait", "Abel", "Helen", "Yohannes", "Mahlet", "Biruk",
)
LAST = (
    "Tesfaye", "Girma", "Alemu", "Bekele", "Haile", "Tadesse", "Kebede",
    "Assefa", "Mekonnen", "Worku", "Gebre", "Desta", "Negash", "Wolde",
    "Fekadu", "Hailu", "Abebe", "Kassahun", "Mulugeta", "Tilahun",
)
LOCATIONS = (
    "Bole, Addis Ababa", "CMC, Addis Ababa", "Piassa, Addis Ababa",
    "Kazanchis, Addis Ababa", "Adama, Oromia", "Hawassa, Sidama",
    "Bahir Dar, Amhara", "Mekelle, Tigray", "Dire Dawa", "Jimma, Oromia",
    "Gondar, Amhara", "Dessie, Amhara", "Debre Birhan, Amhara",
)
SECTORS = (
    ("Agro-processing", "Agro-processing plant", "PRD-PROJECT", 15, 12),
    ("Manufacturing", "Manufacturing workshop", "PRD-PROJECT", 12, 12),
    ("Commercial agriculture", "Irrigated farm", "PRD-PROJECT", 10, 13),
    ("Manufacturing (SME)", "SME equipment lease", "PRD-LEASE", 7, 13),
    ("Tourism", "Hospitality fit-out", "PRD-SME", 8, 12),
)

# Shorter payment strips keep :memory: under Cloud Run limits at 10k+.
_PAY_STATUSES = (
    ["Paid", "Paid", "Due"],
    ["Paid", "Missed", "Due"],
    ["Missed", "Missed", "Due"],
    ["Paid", "Paid", "Paid"],
)


def generate_scale(n: int) -> tuple[
    list[Application], list[Appraisal], list[Loan], list[Borrower], list[AlertItem]
]:
    """Build ``n`` of each core collection. n clamped 0..25000."""
    n = max(0, min(int(n), 25_000))
    rng = random.Random(42)
    apps: list[Application] = []
    aprs: list[Appraisal] = []
    loans: list[Loan] = []
    borrowers: list[Borrower] = []
    alerts: list[AlertItem] = []

    today = datetime.date(2026, 12, 5)

    for i in range(n):
        app_id = f"ZT-{2000 + i}"
        apr_id = f"APR-{2000 + i}"
        loan_id = f"LN-{3000 + i}"
        name = f"{FIRST[i % len(FIRST)]} {LAST[(i * 3) % len(LAST)]}"
        sector, ptype, product_id, term, rate = SECTORS[i % len(SECTORS)]
        loc = LOCATIONS[i % len(LOCATIONS)]
        requested = 400_000 + (i % 40) * 50_000
        down = int(requested * (0.15 + (i % 5) * 0.02))
        prop = requested + down + (i % 7) * 25_000
        income = 25_000 + (i % 30) * 3_000
        created = (today - datetime.timedelta(days=(i % 180) + 1)).isoformat()
        phone = f"+251 9{(i // 100) % 10}{(i // 10) % 10} {100 + (i % 900):03d} {100 + ((i * 7) % 900):03d}"
        email = f"scale.{2000 + i}@example.et"

        # Mix pipeline statuses; every row still gets appraisal + loan + alert.
        bucket = i % 10
        if bucket <= 1:
            status = "New"
            docs = _docs({"id"} if bucket else set())
            decision = None
            apr_status = "Not started"
            note_action = "Collect required documents and schedule appraisal."
        elif bucket <= 3:
            status = "Missing docs"
            docs = _docs({"id", "income"})
            decision = None
            apr_status = "In progress"
            note_action = "Chase remaining documents this week."
        elif bucket == 4:
            status = "Ready to decide"
            docs = _docs({"id", "income", "bank", "title", "photo"})
            decision = None
            apr_status = "Done"
            note_action = "Review appraisal and decide."
        elif bucket == 5:
            status = "Decided"
            docs = _docs({"id", "income", "bank", "title", "photo"})
            decision = Decision(
                outcome="Declined",
                note="Scale-seed decline — fictional demo only.",
                decided_at=created,
                decided_by="Officer",
            )
            apr_status = "Done"
            note_action = "Close file."
        else:
            status = "Decided"
            docs = _docs({"id", "income", "bank", "title", "photo"})
            decision = Decision(
                outcome="Approved",
                note="Scale-seed approval — fictional demo only.",
                decided_at=created,
                decided_by="Officer",
            )
            apr_status = "Done"
            note_action = "Monitor booked loan."

        watch_roll = i % 10
        if watch_roll == 0:
            watch, reasons = "Red", ["Two missed payments — scale seed."]
            severity = "High"
            pay_statuses = _PAY_STATUSES[2]
        elif watch_roll <= 2:
            watch, reasons = "Amber", ["One delayed payment — scale seed."]
            severity = "Medium"
            pay_statuses = _PAY_STATUSES[1]
        else:
            watch, reasons = "Green", []
            severity = "Low"
            pay_statuses = _PAY_STATUSES[0 if watch_roll % 2 == 0 else 3]

        principal = max(50_000, requested - down)
        grace = 1 if term >= 10 else 0
        monthly = round(_monthly_payment(principal, rate, term, grace), 2)
        start = (today - datetime.timedelta(days=30 * (2 + (i % 8)))).isoformat()

        apps.append(Application(
            id=app_id,
            applicant_name=name,
            phone=phone,
            email=email,
            monthly_income=income,
            requested_amount=requested,
            down_payment=down,
            property_value=prop,
            property_type=ptype,
            location=loc,
            term_years=term,
            annual_rate_pct=rate,
            status=status,
            created_at=created,
            decision=decision,
            documents=docs,
            notes=[FollowUpNote(
                id=f"n-{2000 + i}",
                text=f"Scale portfolio file for {name} — fictional MVP seed.",
                nextAction=note_action,
                created_at=created,
                author="Officer",
            )],
            appraisal_id=apr_id,
            product_id=product_id,
            sector=sector,
            project_name=f"{name} — {ptype}",
            grace_years=grace,
            collateral="Machinery / leasehold — fictional",
            milestones=["Site ready", "Machinery in", "Production started"],
        ))

        aprs.append(Appraisal(
            id=apr_id,
            application_id=app_id,
            property_type=ptype,
            location=loc,
            size_sqm=80 + (i % 40) * 5,
            condition=["Fair", "Good", "Very good"][i % 3],
            comparables=[
                ComparableSale(
                    id=f"{apr_id}-C1",
                    address=f"Comp near {loc.split(',')[0]}",
                    sale_date=(today - datetime.timedelta(days=60 + (i % 90))).isoformat(),
                    price=prop * (0.9 + (i % 5) * 0.02),
                    distance_km=0.5 + (i % 8) * 0.3,
                ),
            ],
            estimated_value=prop if apr_status == "Done" else 0,
            basis="Scale-seed comps — fictional.",
            valuation_date=created,
            confidence=["High", "Medium", "Low"][i % 3],
            status=apr_status,
        ))

        loans.append(Loan(
            id=loan_id,
            application_id=app_id,
            borrower_name=name,
            principal=principal,
            annual_rate_pct=rate,
            term_years=term,
            start_date=start,
            monthly_payment=monthly,
            payments=_payments(loan_id, principal, rate, term, start, list(pay_statuses), grace),
            watchlist=watch,
            watch_reasons=reasons,
            notes=[FollowUpNote(
                id=f"ln-n-{3000 + i}",
                text="Scale-seed loan note — fictional.",
                nextAction="Confirm next action on the next review date." if watch != "Green" else "",
                created_at=created,
                author="Officer",
            )] if watch != "Green" else [],
            sector=sector,
            grace_years=grace,
            disbursement_stage="Stage 1 of 3" if i % 3 == 0 else None,
        ))

        borrowers.append(Borrower(
            id=f"BRW-{2000 + i}",
            name=name,
            phone=phone,
            email=email,
            location=loc,
            total_borrowed=principal,
            active_loans=1,
            missed_payments=sum(1 for p in pay_statuses if p == "Missed"),
            watchlist=watch,
            joined_at=created,
        ))

        alerts.append(AlertItem(
            id=f"AL-S-{3000 + i}",
            loan_id=loan_id,
            borrower_name=name,
            severity=severity,  # type: ignore[arg-type]
            message=reasons[0] if reasons else f"Portfolio review due for {name} — scale seed.",
            created_at=created,
            acknowledged=rng.random() < 0.35,
        ))

    return apps, aprs, loans, borrowers, alerts


if __name__ == "__main__":
    apps, aprs, loans, borrowers, alerts = generate_scale(100)
    assert len(apps) == len(aprs) == len(loans) == len(borrowers) == len(alerts) == 100
    assert apps[0].id == "ZT-2000"
    print(f"ok scale_seed: apps={len(apps)} aprs={len(aprs)} loans={len(loans)} "
          f"borrowers={len(borrowers)} alerts={len(alerts)}")
