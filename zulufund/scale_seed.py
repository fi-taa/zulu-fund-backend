"""Bulk fictional portfolio for capacity demos.

Enabled with ``ZULU_FUND_SCALE_SEED=<n>`` (e.g. 3000). Base narrative seed
(ZT-1001…) stays intact; scale rows use ZT-2xxx / APR-2xxx / LN-3xxx ids.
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


def generate_scale(n: int) -> tuple[
    list[Application], list[Appraisal], list[Loan], list[Borrower], list[AlertItem]
]:
    """Build ``n`` fictional applications (plus linked rows). n clamped 0..20000."""
    n = max(0, min(int(n), 20_000))
    rng = random.Random(42)
    apps: list[Application] = []
    aprs: list[Appraisal] = []
    loans: list[Loan] = []
    borrowers: list[Borrower] = []
    alerts: list[AlertItem] = []

    today = datetime.date(2026, 12, 5)

    for i in range(n):
        app_id = f"ZT-{2000 + i}"
        name = f"{FIRST[i % len(FIRST)]} {LAST[(i * 3) % len(LAST)]}"
        sector, ptype, product_id, term, rate = SECTORS[i % len(SECTORS)]
        loc = LOCATIONS[i % len(LOCATIONS)]
        requested = 400_000 + (i % 40) * 50_000
        down = int(requested * (0.15 + (i % 5) * 0.02))
        prop = requested + down + (i % 7) * 25_000
        income = 25_000 + (i % 30) * 3_000
        created = (today - datetime.timedelta(days=(i % 120) + 1)).isoformat()
        phone = f"+251 9{(i // 100) % 10}{(i // 10) % 10} {100 + (i % 900):03d} {100 + ((i * 7) % 900):03d}"
        email = f"scale.{2000 + i}@example.et"

        bucket = i % 10
        if bucket <= 2:
            status = "New"
            docs = _docs({"id"} if bucket else set())
            appraisal_id = None
            decision = None
            note_action = "Collect required documents and schedule appraisal."
        elif bucket <= 4:
            status = "Missing docs"
            docs = _docs({"id", "income"})
            appraisal_id = None
            decision = None
            note_action = "Chase remaining documents this week."
        elif bucket == 5:
            status = "Ready to decide"
            docs = _docs({"id", "income", "bank", "title", "photo"})
            appraisal_id = f"APR-{2000 + i}"
            decision = None
            note_action = "Review appraisal and decide."
        else:
            status = "Decided"
            docs = _docs({"id", "income", "bank", "title", "photo"})
            appraisal_id = f"APR-{2000 + i}"
            outcome = "Approved" if bucket != 9 else "Declined"
            decision = Decision(
                outcome=outcome,
                note="Scale-seed decision — fictional demo only.",
                decided_at=created,
                decided_by="Officer",
            )
            note_action = "Book loan if approved." if outcome == "Approved" else "Close file."

        if appraisal_id:
            apr_status = "Done" if status in ("Ready to decide", "Decided") else "In progress"
            size = 80 + (i % 40) * 5
            value = prop if apr_status == "Done" else 0
            aprs.append(Appraisal(
                id=appraisal_id,
                application_id=app_id,
                property_type=ptype,
                location=loc,
                size_sqm=size,
                condition=["Fair", "Good", "Very good"][i % 3],
                comparables=[
                    ComparableSale(
                        id=f"{appraisal_id}-C1",
                        address=f"Comp near {loc.split(',')[0]}",
                        sale_date=(today - datetime.timedelta(days=60 + (i % 90))).isoformat(),
                        price=prop * (0.9 + (i % 5) * 0.02),
                        distance_km=0.5 + (i % 8) * 0.3,
                    ),
                ],
                estimated_value=value,
                basis="Scale-seed comps — fictional.",
                valuation_date=created,
                confidence=["High", "Medium", "Low"][i % 3],
                status=apr_status,
            ))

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
            appraisal_id=appraisal_id,
            product_id=product_id,
            sector=sector,
            project_name=f"{name} — {ptype}",
            grace_years=1 if term >= 10 else 0,
            collateral="Machinery / leasehold — fictional",
            milestones=["Site ready", "Machinery in", "Production started"],
        ))

        if status == "Decided" and decision and decision.outcome == "Approved":
            loan_id = f"LN-{3000 + i}"
            principal = requested - down
            grace = 1 if term >= 10 else 0
            monthly = round(_monthly_payment(principal, rate, term, grace), 2)
            # Among approved loans only (~30% of apps): ~10% Red, ~20% Amber, rest Green
            watch_roll = (i // 10) % 10
            if watch_roll == 0:
                watch, reasons, statuses = "Red", ["Two missed payments — scale seed."], ["Paid", "Missed", "Missed", "Due", "Upcoming", "Upcoming"]
            elif watch_roll <= 2:
                watch, reasons, statuses = "Amber", ["One delayed payment — scale seed."], ["Paid", "Paid", "Missed", "Due", "Upcoming", "Upcoming"]
            else:
                watch, reasons, statuses = "Green", [], ["Paid", "Paid", "Paid", "Due", "Upcoming", "Upcoming"]
            start = (today - datetime.timedelta(days=30 * (3 + (i % 6)))).isoformat()
            loans.append(Loan(
                id=loan_id,
                application_id=app_id,
                borrower_name=name,
                principal=principal,
                annual_rate_pct=rate,
                term_years=term,
                start_date=start,
                monthly_payment=monthly,
                payments=_payments(loan_id, principal, rate, term, start, statuses, grace),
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
                missed_payments=sum(1 for p in statuses if p == "Missed"),
                watchlist=watch,
                joined_at=created,
            ))
            if watch != "Green":
                alerts.append(AlertItem(
                    id=f"AL-S-{3000 + i}",
                    loan_id=loan_id,
                    borrower_name=name,
                    severity="High" if watch == "Red" else "Medium",
                    message=reasons[0],
                    created_at=created,
                    acknowledged=rng.random() < 0.3,
                ))

    return apps, aprs, loans, borrowers, alerts


if __name__ == "__main__":
    apps, aprs, loans, borrowers, alerts = generate_scale(100)
    assert len(apps) == 100
    assert apps[0].id == "ZT-2000"
    assert any(a.status == "Ready to decide" for a in apps)
    assert len(loans) > 0
    print(f"ok scale_seed: apps={len(apps)} aprs={len(aprs)} loans={len(loans)} "
          f"borrowers={len(borrowers)} alerts={len(alerts)}")
