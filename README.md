# Zulu Fund — Backend (FastAPI)

**Start with [DOCUMENTS.md](DOCUMENTS.md) for document verification, setup and current test results.** Earlier cycle notes below describe the original demo.

Product: **Zulu Fund**, by Zulu Tech PLC. Built from scratch from general
public lending knowledge only.

## Stack

- **FastAPI (Python)** + Pydantic — typed request/response schemas in
  `zulufund/schemas.py`
- **SQLite (demo store)** in `zulufund/store.py` — local file
  `backend/zulu_fund_demo.db`, created and seeded on first run
- Frontend: Next.js 14 + TypeScript + React + Tailwind (see project README)

> **Change note (Dec 2026):** an earlier draft used Next.js API routes
> under `src/app/api/` plus a Node data layer in `src/lib/server/`.
> That layer has been **removed** — it is not the backend. The backend
> is now this FastAPI service. The frontend calls it through the typed
> client in `src/lib/api.ts` and falls back to local demo data if the
> backend is not running.

## How to run

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

- API: http://localhost:8000
- Interactive docs: http://localhost:8000/docs
- Health: http://localhost:8000/health — readiness, not just
  liveness: it reports the demo DB status (`db.status`, `db.mode`,
  `db.applications`; a DB failure returns HTTP 503). See
  "Morning startup" below.

Run the frontend (in another terminal, from the project root) with
`NEXT_PUBLIC_ZULU_FUND_API_URL=http://localhost:8000 npm run dev`.

## Morning startup — exact commands (Cycle 6, verified Dec 4, 2026)

Two terminals, from the project root
`~/workspace/zulu-tech-lending-platform`. No virtualenv activation
needed — the venv binaries are called directly.

**Terminal 1 — backend** (leave it running; `--reload` restarts it
on code changes):

```bash
cd ~/workspace/zulu-tech-lending-platform/backend
.venv/bin/uvicorn main:app --reload --port 8000
```

**Terminal 2 — frontend:**

```bash
cd ~/workspace/zulu-tech-lending-platform
NEXT_PUBLIC_ZULU_FUND_API_URL=http://localhost:8000 npm run dev
```

**Check it is up** (either terminal):

```bash
curl http://localhost:8000/health
```

Expected (file store, seeded demo data):

```json
{"status":"ok","service":"zulu-fund-api","version":"0.1.0",
 "db":{"status":"ok","mode":"file","applications":6,
       "path":"/home/hatch/workspace/zulu-tech-lending-platform/backend/zulu_fund_demo.db"}}
```

- `db.mode` is `file` for the normal demo DB and `memory` when
  started with `ZULU_FUND_DB=:memory:` (fresh seed on every restart).
- If the backend will not start with `address already in use`, a
  server from an earlier session is still holding port 8000 — check
  `curl http://localhost:8000/health` first; if it answers, the API
  is already up and there is nothing to start.
- Frontend: http://localhost:3000. If the backend is down, the
  frontend falls back to local demo data (see the note at the top).
- To re-seed the demo data, stop the backend, delete
  `backend/zulu_fund_demo.db`, and start it again.

## API routes — 89 operations, 71 paths (full list; also at /docs)

### Auth / demo
| Method | Route | Purpose |
| --- | --- | --- |
| POST | `/api/auth/login` | Demo login (any demo email + role; no real passwords) |
| GET | `/api/auth/me` | Current demo user |
| GET | `/api/auth/roles` | Borrower / Officer / Appraiser |

### Applications & decisions
| Method | Route | Purpose |
| --- | --- | --- |
| GET / POST | `/api/applications` | List / create (documents start incomplete) |
| GET / PATCH / DELETE | `/api/applications/{id}` | One / update / delete |
| POST | `/api/applications/{id}/submit` | Re-derive status from documents |
| POST | `/api/applications/{id}/decision` | Approve / Request more info / Decline + note |
| PUT / GET | `/api/applications/{id}/documents/{doc_id}/attachment` | Upload and validate or download a specific revision |
| POST | `/api/applications/{id}/documents/{doc_id}/review` | Officer approval or rejection |
| POST | `/api/applications/{id}/notes` | Add a follow-up note |
| GET | `/api/applications/{id}/history` | Timeline for the application |

### Sizer & scenarios
| Method | Route | Purpose |
| --- | --- | --- |
| POST | `/api/sizer/calculate` | Monthly payment / interest / cost (server maths; `grace_years` makes the first months interest-only) |
| GET / POST | `/api/sizer/scenarios` | List / save a scenario (saved scenarios carry `grace_years`, Cycle 6) |
| GET / DELETE | `/api/sizer/scenarios/{id}` | One / delete |
| POST | `/api/sizer/scenarios/{id}/compare` | Compare a saved scenario with new terms (saved side re-runs with its stored `grace_years`, Cycle 6) |

### Loan products & rules
| Method | Route | Purpose |
| --- | --- | --- |
| GET / POST | `/api/products` | List / create (DBE-style: sector, grace, equity) |
| GET / PATCH / DELETE | `/api/products/{id}` | One / update / delete |
| POST | `/api/products/{id}/rules-check` | LTV / term / income / amount / rate / active |

### Borrowers
| Method | Route | Purpose |
| --- | --- | --- |
| GET / POST | `/api/borrowers` | List / create |
| GET / PATCH | `/api/borrowers/{id}` | One (with loans + applications) / update |

### Appraisals & comparables
| Method | Route | Purpose |
| --- | --- | --- |
| GET / POST | `/api/appraisals` | List / create |
| GET / PATCH | `/api/appraisals/{id}` | One / update |
| POST | `/api/appraisals/{id}/complete` | Mark Done (unblocks decisions) |
| GET / POST | `/api/appraisals/{id}/comparables` | List / add a comparable sale |
| DELETE | `/api/appraisals/comparables/{id}` | Delete a comparable |

### Loans & payments
| Method | Route | Purpose |
| --- | --- | --- |
| GET / POST | `/api/loans` | List / book from an Approved application |
| GET | `/api/loans/{id}` | One loan + schedule |
| GET | `/api/loans/{id}/schedule` | Full grace-aware amortisation schedule (interest-only grace months, then amortisation) + stored instalment rows |
| POST | `/api/loans/{id}/payments` | Mark a payment Paid / Missed / Due / Upcoming |
| POST | `/api/loans/{id}/notes` | Add a follow-up note |
| GET | `/api/payments` | All payments (filter by status) |
| GET | `/api/payments/upcoming` | Due + upcoming |
| GET | `/api/payments/overdue` | Missed payments |
| GET | `/api/payments/{id}` | One payment |
| POST | `/api/payments` | Record a payment (marks scheduled payment Paid) |
| POST | `/api/payments/{id}/mark` | Mark one payment |

### Early warning, alerts, follow-ups
| Method | Route | Purpose |
| --- | --- | --- |
| GET | `/api/early-warning/watchlist` | Amber + Red loans |
| GET | `/api/early-warning/risk-score/{loanId}` | Risk score (0–100) + reasons + scored components |
| GET | `/api/early-warning/risk-scores` | Risk scores for all loans, highest first |
| GET | `/api/early-warning/scoring-rules` | The published scoring rules + level thresholds |
| GET | `/api/alerts` | List (filter by acknowledged) |
| GET | `/api/alerts/{id}` | One alert |
| POST | `/api/alerts/{id}/acknowledge` | Acknowledge |
| GET / POST | `/api/follow-ups` | List / create a follow-up |

### Dashboard, reports, settings, users, notifications
| Method | Route | Purpose |
| --- | --- | --- |
| GET | `/api/dashboard/stats` | Waiting / ready / pending / at-risk / portfolio |
| GET | `/api/dashboard/due-today` | Payments due now |
| GET | `/api/dashboard/pending` | Waiting applications + appraisals |
| GET | `/api/dashboard/at-risk` | At-risk loans |
| GET | `/api/reports` | List reports |
| GET | `/api/reports/summary` | Summary + totals |
| GET | `/api/reports/{id}` | One report |
| GET | `/api/reports/{id}/export` | CSV export (one report) |
| GET | `/api/reports/export/loans.csv` | CSV: live loan book + disbursed amounts |
| GET | `/api/reports/export/applications.csv` | CSV: live applications + decisions |
| GET | `/api/reports/export/payments.csv` | CSV: live payment schedule (all loans) |
| GET / PUT | `/api/settings` | Lending settings (LTV, term, income, rates) |
| GET | `/api/users` | List demo users |
| GET | `/api/users/{id}` | One user |
| PATCH | `/api/users/{id}/role` | Change a demo user's role |
| GET | `/api/notifications` | List (unread filter) |
| POST | `/api/notifications/{id}/read` | Mark one read |
| POST | `/api/notifications/read-all` | Mark all read |

### Audit trail (Cycle 1)
| Method | Route | Purpose |
| --- | --- | --- |
| GET | `/api/audit-log` | All entries (filter: entity_type, entity_id, action, limit) |
| GET | `/api/audit-log/{id}` | One entry |
| GET | `/api/applications/{id}/audit` | Trail for one application |
| GET | `/api/loans/{id}/audit` | Trail for one loan (incl. its payment + milestone events) |

**Filtering by `action` (Cycle 16):** the `action` query parameter is an
exact match against the stored display string — case- and
space-sensitive, no partial or snake-case matching. `?action=Loan
booked` returns the bookings; `?action=loan_booked` returns nothing.
The action strings the trail actually uses:

| Action | When it is written |
| --- | --- |
| `Application created` | `POST /api/applications` |
| `Application submitted` | `POST /api/applications/{id}/submit` |
| `Application updated` | `PATCH /api/applications/{id}` |
| `Application deleted` | `DELETE /api/applications/{id}` |
| `Decision: Approved` / `Decision: Request more info` / `Decision: Declined` | `POST /api/applications/{id}/decision` |
| `Document {document_id}: {old_label} -> {new_label}` | `POST /api/applications/{id}/documents` (labels vary per document) |
| `Loan booked` | `POST /api/loans` |
| `Appraisal created` | `POST /api/appraisals` |
| `Appraisal completed` | `POST /api/appraisals/{id}/complete`, or `PATCH` to `Done` |
| `Appraisal status changed` | `PATCH /api/appraisals/{id}` to any other status |
| `Payment {payment_id} marked {Paid\|Missed\|Upcoming\|Due}` | `POST /api/loans/{id}/payments/mark` (payment id and status vary) |
| `Application note added` | `POST /api/applications/{id}/notes` (Cycle 23) |
| `Loan note added` | `POST /api/loans/{id}/notes` (Cycle 23) |
| `Disbursement tranche added` / `verified` / `released` / `rejected` | Milestone add / verify / disburse / reject |

The three dynamic forms (`Decision: …`, `Document …: … -> …`,
`Payment … marked …`) can only be filtered by their full exact string,
e.g. `?action=Decision: Approved`.

### Disbursement milestones (Cycle 1) — staged DBE disbursement
| Method | Route | Purpose |
| --- | --- | --- |
| GET / POST | `/api/loans/{id}/milestones` | List (+ planned/disbursed/remaining totals) / add a tranche |
| GET | `/api/milestones/{id}` | One tranche |
| POST | `/api/milestones/{id}/verify` | Pending → Verified (officer checks the evidence) |
| POST | `/api/milestones/{id}/disburse` | Verified → Disbursed (releases the money) |
| POST | `/api/milestones/{id}/reject` | Pending/Verified → Rejected |

Validation: Pydantic rejects bad input with 422/400; missing records
return 404; a duplicate decision returns 409; an **approval** is
**blocked with 422 until the linked appraisal is `Done`** (an approval with no
completed appraisal is also blocked). Declining or asking for more
information is not blocked — no money moves on those outcomes.
Marking payments re-derives the watchlist from the current missed
count: 1 missed → Amber, 2+ missed → Red, 0 missed → Green again.

### Principal definition (Cycle 4) — financed amount, everywhere

`Loan.principal` is the amount the loan amortises and the amount the
milestone cap is checked against. One rule, backend and frontend:

**FINANCED amount = `requested_amount − down_payment`** (floored at 0).
The borrower only borrows what they have not already paid as equity —
the same basis the LTV and affordability checks assume. `POST
/api/loans` (`store.create_loan`) books it; the saved sizer scenarios
(`POST /api/sizer/scenarios`, `POST /api/sizer/scenarios/{id}/compare`)
finance `amount − down_payment` (SC-01's ETB 10,801.51/month is the
payment on ETB 900,000, not on the ETB 1,200,000 asked); the
frontend's local booking flow (`src/lib/store.tsx`) books the same
amount; and the seeded loans carry it:

| Loan | Requested | Down payment | Financed principal | Monthly (post-grace) | Grace interest-only |
| --- | --- | --- | --- | --- | --- |
| LN-2001 | 1,500,000 | 400,000 | **1,100,000** | 13,546 | 11,000 |
| LN-2002 | 1,200,000 | 300,000 | **900,000** | 11,083 | 9,000 |
| LN-2003 | 2,000,000 | 600,000 | **1,400,000** | 14,664 | 12,833 |
| LN-2004 | — (see below) | — | **900,000** | 12,310 | 9,000 |

Portfolio total is ETB 4,300,000. Reports follow the same basis:
`total_disbursed` is the sum of the financed principals booked in the
period — Nov ETB 1,100,000 (LN-2001), Oct ETB 900,000 (LN-2002),
Q4 ETB 3,400,000. That figure is BOOKED principal, not cash out the
door: the live cash actually disbursed is `total_disbursed_etb` on
`GET /api/dashboard/stats` and `GET /api/reports/summary` (Cycle 23) —
the sum of Disbursed tranches across the book (seed: ETB 600,000,
LN-2001's one disbursed tranche). Do not confuse the two.
LN-2001's tranches were rescaled to the financed
principal (ETB 600,000 + 300,000 + 200,000 = 1,100,000); the old
600k + 500k + 400k = 1,500,000 would have violated the tranches ≤
principal cap. The rule is pinned by `tests/test_cycle4.py`
(`test_create_loan_books_financed_amount`,
`test_seeded_loans_are_financed_of_their_applications`,
`test_ln2001_milestones_rescaled_to_financed_principal`).

One exception: LN-2004's principal is ETB 900,000, which matches
*neither* ZT-1002's requested ETB 880,000 *nor* its net ETB 660,000 —
it predates that application (a later top-up request) and is a
historical principal. Do not re-derive it from ZT-1002.

### Schedule / sizer agreement (Cycle 4)

`GET /api/loans/{id}/schedule` and `POST /api/sizer/calculate` run
the same simulation (`store._amortisation_rows`, mirroring the
frontend's `amortizationSchedule`): grace months interest-only, then
amortisation over the remaining term. Their totals agree to the cent
with each other and with the frontend's `scheduleTotals` — Cycle 3
they were computed two ways and differed by a few cents. Note the
two rounding conventions: `total_cost` / `total_paid` is the sum of
the rounded row payments and `total_interest` the sum of the rounded
row interest, so `total_interest` differs from
`total_cost − principal` by up to ~ETB 0.50. The frontend's
`calculateSizer` sends the full term plus `grace_years` (fixed in
Frontend Cycle 5, Dec 3, 2026 — it previously sent the post-grace
term with no grace field, the pre-Cycle-3 workaround, whose totals
excluded the grace interest); the backend accepts `grace_years`
directly and the server totals now include the grace interest and
agree to the cent with the local `scheduleTotals`. The frontend
calls `GET /api/loans/{id}/schedule` via `getLoanSchedule` in
`src/lib/api.ts` (also Frontend Cycle 5, Dec 3, 2026; the loan
detail page shows the backend schedule when available and falls
back to a locally computed one when the backend is down) — the
response is a superset of the frontend's `AmortisationRow` (adds
`due_date` and `interest_only`).

### Saved scenarios and grace (Cycle 6)

`SizerScenarioCreate` / `SizerScenario` carry an optional
`grace_years` (whole years, 0–30, default 0). The stored monthly
payment is the **post-grace** payment for that grace: the first
`grace_years × 12` months are interest-only, then the loan amortises
over the remaining term — the same simulation as `POST
/api/sizer/calculate` and `GET /api/loans/{id}/schedule`. `POST
/api/sizer/scenarios/{id}/compare` re-runs the saved side with the
scenario's own stored grace (before Cycle 6 it always re-ran the
saved side no-grace, so a grace scenario compared as if it had no
grace).

**Seeded scenarios are no-grace by definition.** SC-01 (ETB
1,200,000 ask, ETB 300,000 down, 12%, 15y) and SC-02 (same, 10y)
are seeded with `grace_years: 0`, and their stored payments are
unchanged: SC-01 ETB 10,801.51/month, SC-02 ETB 12,912.39/month
— the no-grace payments on the financed ETB 900,000, reproduced
exactly by the live sizer with `grace_years: 0`. A grace scenario
must be saved explicitly with `grace_years > 0` (e.g. the same
terms with 2 grace years store ETB 11,418.00/month, 24
interest-only months at ETB 9,000). Rows saved before Cycle 6 carry
no `grace_years` key and read back as 0 — the stored monthly
payment is untouched.

### Audit trail (Cycle 4)

Every decision, appraisal completion, loan booking, payment marking,
milestone transition and document toggle writes an append-only entry
with actor + note + old → new status (in the note, or in `details`
for decisions). Gaps closed in Cycle 4: appraisal completion via
`PATCH /api/appraisals/{id}` (previously only `POST …/complete` was
logged), document toggles (previously hardcoded actor, no note, new
state only), application submit / PATCH / delete (previously
unlogged), milestone transitions (previously no old → new state), and
payment marking with a supplied note (the note used to replace the
old → new transition). `POST /api/applications/{id}/documents`
accepts optional `actor` / `note`; `PATCH /api/applications/{id}`
accepts optional `actor`; `POST /api/loans/{id}/milestones` accepts
optional `actor`.

## Demo store vs production

**Demo (tonight):** SQLite file, seeded with fictional demo data
(`zulufund/seed.py`, 6 applications, 3 appraisals, 4 loans). Set
`ZULU_FUND_DB=:memory:` for a fresh in-memory store on every restart,
or delete `zulu_fund_demo.db` to re-seed. No auth, no real data — do not
use with real applicants. Demo audit trail: entries are written for
decisions, appraisal completions, loan bookings, payment changes,
document changes and milestone events (seeded only with the decision
on ZT-1006 and the four loan bookings, which are already in the data).

**Planned production swap (same API shape, no frontend change):**

1. PostgreSQL + SQLAlchemy 2.0 (async) — replace `zulufund/store.py`
   internals with SQLAlchemy models driven by `DATABASE_URL`
   (`postgresql+psycopg://…`); keep every function name and every
   Pydantic schema unchanged. SQLite JSON text columns become JSONB
   columns or normalised tables.
2. Alembic migrations for the schema.
3. Auth: JWT / session auth, role-based access (Borrower / Officer /
   Appraiser), per-endpoint permissions, audit log for decisions and
   payment changes.
4. Then: document upload + verification, credit-bureau checks,
   bank/payment integration (e.g. Telebirr/Chapa), and the DBE connection.

## DBE research notes — why the API looks like this

Full research lives in the project [`README.md`](../README.md)
("DBE research" section, accessed Dec 3, 2026). The points that shape
this API:

- **DBE is project-based, not retail.** Mandate: medium- and
  long-term development credit to viable projects in commercial
  agriculture, agro-processing, manufacturing, mining / extractives and
  SME lease financing. That is why applications carry a project,
  sector, milestones, grace years and a collateral description — and why
  there is no consumer pricing anywhere in the API.
- **Rates — use the published band, quote nothing live.** DBE's own
  site states lending rates of 7–13%, and the demo products use that
  band. But Jan 2025 press reporting put agriculture at 13% and
  manufacturing at 18% from Jan 1, 2025. The product
  `min_rate_pct` / `max_rate_pct` fields are demo illustrations; the
  pilot must confirm live sector rates with DBE before any rate is
  quoted to anyone.
- **Equity 20–30% (verify the floor).** Current guides say typically
  20–30% of total project cost; older DBE policy set a 30% minimum.
  Demo products use 20–25% (lease 15%, because DBE retains title).
  If DBE confirms the 30% floor still applies to project loans, the
  product `equity_pct` values must rise.
- **The process is the state machine.** Document screening → due
  diligence → appraisal → loan-committee decision → staged
  disbursement → monitoring → rehabilitation / recovery. The endpoints
  follow it: documents require AI and officer review, appraisal `complete` (which unblocks
  decisions with 422 until Done), decision with a mandatory note,
  booking a loan from an Approved application, staged
  `disbursementStage`, and payments that re-derive the watchlist
  (1 missed → Amber, 2+ → Red).
- **Early warning is the point.** DBE's NPL ratio was 57.6% in 2020,
  fell to 6.5–7.8% in 2024, and was reported back up at 13.4% on
  Dec 3, 2026 — still below the National Bank of Ethiopia's 15%
  ceiling, but the turnaround is not locked in. DBE's own NPL work
  names failure to act on early-warning signals from monitoring
  reports as a root cause. That is what `/api/early-warning/*`,
  `/api/alerts` and `/api/follow-ups` exist for: every at-risk loan
  needs a named next action, an owner and a date, not just a flag.
- **Lease is first-class.** Lease approvals grew from ETB 900 million
  to ETB 27 billion in FY 2023/24; SMEs with capital ETB 500,000–10
  million; DBE procures the equipment and ownership transfers at the
  end. Lease products therefore allow up to 85% LTV and 15% equity —
  different from project loans, because the bank holds title.
- **FX:** the demo rate is 1 USD = 162 ETB (Dec 2026), set in
  `schemas.py` (`FundSettings.usd_rate`) and in `seed.py` — the old
  140 rate was replaced in Cycle 2. If the market rate moves, update
  both places together with the frontend rate (`src/lib/data.ts`
  `usdRate`, settings default), not piecemeal.
- **Demo-data sync:** `zulufund/seed.py` mirrors the frontend demo
  data in `src/lib/data.ts` field for field. Any correction to an
  amount, rate, term, watch reason or report total in one file must be
  applied identically in the other — including the Dec 3, 2026 fixes
  (Hanna ZT-1002 880k / 220k, Dawit ZT-1003 720k / 180k, Yonas ZT-1005
  490k / 90k at 13% over 7 years, the LN-2004 production-delay reason,
  and the corrected monthly-report totals).

## Tests

```bash
cd backend
pip install -r requirements.txt
python -m pytest tests/ -v
```

`tests/test_api.py` uses FastAPI's `TestClient` against an in-memory
database (`ZULU_FUND_DB=:memory:`) and covers health, list/get,
the decision-blocking rule, and marking a payment.
`tests/test_cycle1.py` covers the Cycle 1 work: sizer extra-payment
maths, full-term loan schedules with grace interest-only, decision and
PATCH guards, appraisal/comparable validation, watchlist recovery,
audit trail, risk-score components, milestone verify → disburse flow,
portfolio CSV exports, and the OpenAPI operation count.
`tests/test_cycle2.py` covers the Cycle 2 frontend/backend sync
(research fixes, USD rate 162, PATCH appraisal link, sizer seed
scenarios vs live maths). `tests/test_cycle3.py` covers the Cycle 3
work: the full frontend/backend agreement sweep (post-grace monthly
payments, start-day due dates, application milestones, product
descriptions, disbursement stages), the grace-aware schedule endpoint,
and grace-aware sizer maths. `tests/test_cycle4.py` covers the Cycle 4
work: the schedule/sizer contract (exact totals vs the frontend's
figures, grace flags, 404s), audit-trail completeness (actor + note +
old → new status for decisions, appraisal completion via both routes,
loan booking, payment marking, milestone transitions, document
toggles, submit / PATCH / delete), and the pinned financed-principal rule.
`tests/test_cycle5.py` covers the Cycle 5 work: the final API contract
sweep (every endpoint group answers, 404s on unknown ids), the
grace == full-term booking end to end, the financed-principal flow end
to end, invalid `start_date` on booking (422, not 500), appraisal and
product PATCH validation, follow-ups needing a target, and the sizer
scenario floor when the down payment exceeds the amount.
`tests/test_cycle6.py` covers the Cycle 6 work: saved-scenario grace
(create stores `grace_years` and the post-grace payment, omitted grace
defaults to 0, bad grace is 422, compare re-runs the saved side with
its stored grace, the seeded SC-01/SC-02 are no-grace by definition
with unchanged payments, pre-Cycle-6 rows without a grace key read
back as 0), the /health readiness check (demo DB status, mode,
application count, live not hardcoded), and the OpenAPI counts.

## Cycle 4 backend QA notes (Dec 3, 2026)

1. **Sizer/schedule drift (few cents)** — `sizer_calculate` used
   closed-form totals while `loan_schedule` summed rounded rows, so
   the two disagreed by up to ~ETB 0.50 (e.g. no-grace 900k:
   sizer 1,044,272.26 vs frontend 1,044,272.19). Both now run one
   shared simulation (`store._amortisation_rows`, mirroring the
   frontend's `amortizationSchedule`); sizer totals, schedule totals
   and the frontend's `scheduleTotals` agree to the cent. The
   Cycle 3 test tolerances (abs=100) are tightened to abs=0.01.
2. **Audit gaps** — appraisal completion via PATCH, document toggles
   (hardcoded actor, no note, new state only), application submit /
   PATCH / delete, milestone old → new state, and payment marking
   with a supplied note (the note replaced the transition) are all
   logged now, each with actor + note + old → new status.
3. **Principal rule — unified to financed (follow-up)** — the
   decision taken with the frontend is NET: `create_loan` now books
   `max(0, requested_amount − down_payment)`. Seeded loans rescaled
   (LN-2001 1,100,000 / LN-2002 900,000 / LN-2003 1,400,000; LN-2004
   keeps its historical 900,000), LN-2001 tranches rescaled to
   600k + 300k + 200k = 1,100,000, borrower totals and reports
   rescaled (portfolio ETB 4,300,000; Nov 1.1M / Oct 0.9M / Q4 3.4M),
   seed audit notes updated. Tests pin the financed rule, including
   the down-payment-exceeds-request floor at zero and the milestone
   cap holding exactly at the principal. See "Principal definition"
   above. (The earlier Cycle 4 note describing this as an open
   decision is superseded.)
4. **FX note** — the README still described the demo rate as the stale
   140 ETB/USD; the code has used 162 since Cycle 2 (`schemas.py`
   `FundSettings.usd_rate`, `seed.py`). Note corrected.
5. **Frontend wiring — fixed in Frontend Cycle 5 (Dec 3, 2026),
   not this agent's files.** `getLoanSchedule` now exists in
   `src/lib/api.ts` and the loan detail page calls it (verified live:
   all 180 LN-2001 rows match the local schedule exactly, totals
   agree to the cent), and `calculateSizer` now sends the full term
   plus `grace_years` (the post-grace-term workaround is dropped, so
   server totals include grace interest). The stale "backend has no
   grace field" comments are removed. See "Schedule / sizer
   agreement" above.
6. **Known edge, now aligned** — the backend caps grace at
   `term − 1 month` so at least one month amortises; the frontend's
   `amortizationSchedule` caps grace the same way since Frontend
   Cycle 5, Dec 3, 2026 (it previously allowed grace == full term,
   all interest-only, balance never falling). Only matters if
   grace_years >= term_years.

Tests: 62 → 82 passed (`tests/test_cycle4.py`, 20 tests). OpenAPI
unchanged: 89 operations, 71 paths (no new routes; request schemas
gained optional `actor` / `note` fields only).

## Cycle 5 backend QA notes (Dec 3, 2026)

Final API contract sweep against a live server (`ZULU_FUND_DB=:memory:`
uvicorn on port 8001): 185 checks across every endpoint group — auth,
applications, sizer, products, borrowers, appraisals, loans/schedule,
payments, early warning, dashboard, reports/CSV, settings, users,
notifications, audit, milestones — plus a full end-to-end flow
(create → appraise → decide → book → schedule → audit). No 500s
anywhere; every unknown id returns 404; PATCH on a decided application
returns 409; a duplicate decision returns 409; approval without a Done
appraisal returns 422.

1. **Grace == full term — verified live, cap documented.** The backend
   caps grace at `term − 1 month` (`store._amortisation_rows` /
   `create_loan`), so at least one month amortises. Booked live: a
   2-year term with 2 grace years, ETB 500,000 financed at 12% →
   23 interest-only months + 1 amortising month of ETB 505,000, final
   balance ETB 0, schedule total ETB 620,000 / interest ETB 120,000,
   exactly matching the sizer. Grace above the term (9 years on a
   5-year term) caps the same way: 59 grace months. (Update: the
   frontend's `amortizationSchedule` caps grace the same way since
   Frontend Cycle 5, Dec 3, 2026 — it no longer allows grace ==
   full term.)
2. **Financed principal — verified live end to end.** Application
   ETB 1,000,000 requested, ETB 250,000 down, 5 years, 12%, 1 grace
   year → booked loan principal ETB 750,000, monthly ETB 19,750.38,
   60 instalments (12 interest-only), stored instalment rows sum
   ETB 1,038,018.24 = schedule `total_paid` = sizer `total_cost`,
   interest ETB 288,018.10 on both. The audit trail records
   "Loan booked … principal ETB 750,000, 60 instalments, 12
   interest-only grace months." Down payment above the request books
   a zero principal (floor at 0).
3. **Validation gaps closed (all returned 200/201 before, now 422).**
   `PATCH /api/appraisals/{id}` accepted a negative `estimated_value`
   or `size_sqm`; `PATCH /api/products/{id}` accepted LTV 150%,
   negative `max_amount`, a 0-year term, negative equity, or
   `min_rate_pct` above the stored `max_rate_pct`; `POST /api/products`
   accepted `min_rate_pct` > `max_rate_pct`, negative `grace_years`
   or negative `equity_pct`; `POST /api/follow-ups` accepted a
   follow-up with neither `loan_id` nor `application_id` (orphaned —
   it appears in no loan book or application timeline). Bounds now
   mirror the create schemas; rate ordering is checked on the stored
   model and, for PATCH merges, in the router before save (so the
   caller gets a 422, not an unhandled 500 from model validation).
4. **Invalid `start_date` on booking is a 422, not a 500** (it already
   was, via the router's `ValueError` mapping — verified live for
   `"not-a-date"`, `"2026-13-45"`, `"2026-02-30"`, `"12/01/2026"`).
   The store now raises a readable
   `"start_date must be a valid YYYY-MM-DD date"` instead of the raw
   `date.fromisoformat` message, and a rejected booking leaves no
   partial loan behind.
5. **Sizer scenario floor.** `POST /api/sizer/scenarios` with a down
   payment above the amount used to feed a negative principal to the
   sizer and silently store a 0-payment scenario; the financed amount
   is now clamped with `max(0, …)` in both create and compare, the
   same floor the loan booking rule uses.
6. **Not bugs (sweep artefacts / seed data).** The sweep's two
   "failures" were script artefacts: a milestone on LN-2001, whose
   tranches already total its principal (correctly 422 over-cap), and
   a 1-character milestone title (correctly 422 `min_length`). The
   milestone flow was re-verified live on LN-2002: create 201,
   disburse-before-verify 422, verify 200, verify-again 422, disburse
   200, disburse-again 422, reject-after-disburse 422, over-cap 422,
   exactly-at-cap 201, disbursement stage string updated.
   `POST /api/products/{id}/rules-check` returning `passed: false`
   for the first seeded product is correct seed data: PRD-IDEA is
   inactive. `GET /api/payments?status=<unknown>` returns an empty
   list (200) — a filter, not an error.
7. **Left as-is (documented, no change).** `GET
   /api/early-warning/risk-score/{id}` returns the score object
   directly (no envelope) while the list endpoint wraps in
   `{"risk_scores": …, "count": …}` — the established contract the
   frontend uses; changing the envelope would break it.
   `GET /api/audit-log?limit=0` returns 1 entry (`max(1, limit)` in
   the store) — odd but harmless and long-standing.

Tests: 82 → 112 passed (`tests/test_cycle5.py`, 30 tests). OpenAPI
unchanged: 89 operations, 71 paths (no new routes; validation only).
Frontend build verified passing (Next.js production build, exit 0)
— report only, no frontend files touched.

## Cycle 6 backend QA notes (Dec 4, 2026)

1. **Saved scenarios are grace-aware now.** `SizerScenarioCreate` /
   `SizerScenario` gained optional `grace_years` (0–30, default 0);
   create stores it and computes the post-grace payment, compare
   re-runs the saved side with its stored grace. Before this, a saved
   grace scenario could not exist and compare always ran the saved
   side no-grace. Verified live: same terms (900,000 @ 12%, 15y)
   with 2 grace years store ETB 11,418.00/month, 24 interest-only
   months at ETB 9,000; compare against the no-grace terms gives a
   monthly difference of ETB −616.49.
2. **Seeded SC-01/SC-02 are no-grace by definition, payments
   unchanged.** Both are seeded with `grace_years: 0` (SC-01 ETB
   10,801.51, SC-02 ETB 12,912.39 — the no-grace payments on the
   financed ETB 900,000). The demo DB file was re-seeded so the
   stored rows carry the field explicitly; rows saved before Cycle 6
   (no `grace_years` key) still read back as 0 via the schema
   default, pinned by a test that inserts a legacy row.
3. **/health is a readiness check now.** It returns the demo DB
   status alongside `status: ok` — `db.status`, `db.mode`
   (`file` / `memory`), `db.applications` (6 seeded), and the file
   `db.path` in file mode; a DB failure returns HTTP 503. Verified
   live on port 8001 (file store) and in tests (`:memory:`).
4. **Morning startup documented** ("Morning startup — exact
   commands" above): backend `.venv/bin/uvicorn main:app --reload
   --port 8000`, frontend `NEXT_PUBLIC_ZULU_FUND_API_URL=
   http://localhost:8000 npm run dev`, `curl
   http://localhost:8000/health` to confirm. Verified end to end
   from a stopped state (health ok, /docs 200, /scenarios 200).
   A stale server from Dec 3 20:35 was still holding port 8000
   (uvicorn `--reload`, so it had picked up the Cycle 6 code); it
   was stopped so the morning start is clean, and no server is left
   running.
5. **Frontend build — flaky, then passing (report only).** `npm run
   build` failed twice with `ENOENT` on Next's own manifest files
   (`.next/build-manifest.json`, then `server/pages-manifest.json`)
   after successful compilation and type-checking — and each missing
   file existed immediately afterwards. A third run, with no source
   change, passed (exit 0, all routes listed). No frontend files
   touched; the failures look like a build-manifest read race in
   this environment, not a source error. If it recurs in the
   morning, re-running the build is the first step.

Tests: 112 → 122 passed (`tests/test_cycle6.py`, 10 tests). OpenAPI
unchanged: 89 operations, 71 paths (no new routes; schemas gained an
optional `grace_years` field only).

## Cycle 1 backend QA notes (Dec 3, 2026)

Bugs found and fixed in this cycle:

1. **Sizer extra-payment maths** — `sizer_calculate` added the extra
   payment to the monthly amount and multiplied by the full term, so
   extra payments *increased* total interest. Now simulated month by
   month: extra payments shorten the term and reduce total interest.
2. **Loan schedule only 12 instalments** — `create_loan` generated 12
   payments whatever the term (a 15-year loan showed 1 year). Now the
   full `term_years × 12` schedule, matching the frontend's own
   amortisation model.
3. **Grace period ignored at booking** — grace years were not copied
   onto the loan and every instalment charged full principal +
   interest from month 1. Grace months are now interest-only
   (`interest_only: true` on the payment), then the loan amortises
   over the remaining term.
4. **Seed sizer scenarios used the wrong basis** — SC-01/SC-02 monthly
   payments were computed on the gross amount (ETB 1,200,000) while
   the API computes on amount − down_payment (ETB 900,000): 14,400 →
   10,801.51 and 17,216 → 12,912.39.
5. **Project fields dropped on create** — `ApplicationCreate` did not
   declare `sector`, `project_name`, `grace_years`, `collateral` or
   `milestones`, so Pydantic silently dropped them even though the
   frontend sends them. All five are now declared and stored.
6. **Watchlist never recovered** — once Amber/Red, a loan stayed there
   even after the missed payment was caught up, and the derived
   reason ("Two or more missed payments") went stale. The watchlist
   and derived reasons are now re-derived from the current missed
   count on every payment change.
7. **Decision gate too broad** — any decision was blocked while an
   appraisal was pending. Only approvals are blocked now; declining
   or requesting more information is allowed (no money moves).
8. **PATCH bypasses** — PATCH could set status `Decided` directly and
   change terms on an already-decided application, bypassing the
   appraisal gate. Both are now rejected (400 / 409), and PATCH
   numeric fields are range-validated (term 1–20y, rate 0–40%).
9. **Documents changeable after decision** — toggling a document on a
   decided application is now rejected (409).
10. **Risk score double-counted** — missed payments fed the score
    directly *and* again via the watchlist (which is itself derived
    from the missed count). The score is now three transparent
    components (missed +30 each, cap 60; past-due-but-unmarked +15;
    ageing of oldest missed +5 per 30 days, cap 15), published at
    `GET /api/early-warning/scoring-rules` and itemised per loan.
11. **Appraisals for ghost applications** — creating an appraisal no
    longer succeeds for a non-existent application (404), duplicate
    appraisal/product ids return 409, and comparables validate
    price > 0 / distance ≥ 0 (was an unhandled 500 on bad input).
12. **`/api/dashboard/due-today` returned every Due instalment** —
    now only Due instalments whose due date has arrived.
13. **`/api/payments/{id}/mark` ignored a mismatched body id** —
    now 400 when body `payment_id` differs from the URL.
14. **ID generation could crash** — `split("-")[1]` raised IndexError
    on non-standard ids; a tolerant helper is used now.

New in this cycle: audit trail (`audit_log` table, 4 read endpoints,
seeded with the 5 pre-recorded events), disbursement milestones
(`milestones` table, 6 endpoints, tranches capped at principal,
verify → disburse state machine, loan `disbursement_stage` kept in
step, LN-2001 seeded with 3 tranches totalling its ETB 1,500,000
principal — rescaled to the financed ETB 1,100,000 in Cycle 4), risk-score list + rules endpoints, and live portfolio
CSV exports (loans / applications / payments). The frontend does not
yet call the new endpoints — it falls back to local demo data for
those areas; wiring them into `src/lib/api.ts` is frontend work.
(Update, Frontend Cycle 5, Dec 3, 2026: the schedule endpoint is now
wired via `getLoanSchedule`, and the audit trail is shown on the
application and loan detail pages.)

## Cycle 3 backend QA notes (Dec 3, 2026)

Full frontend-vs-backend agreement sweep against `src/lib/data.ts`,
verified live over HTTP (freshly re-seeded demo DB):

1. **Seed monthly payments ignored grace** — seed loans used the
   no-grace payment over the full term (LN-2001 ETB 18,003). They now
   use the post-grace amortising payment (LN-2001 18,471 / LN-2002
   14,777 / LN-2003 20,949 / LN-2004 12,310), matching the frontend.
   (Those were the gross-principal figures; Cycle 4 rescaled the
   principals to financed amounts, so the current payments are
   LN-2001 13,546 / LN-2002 11,083 / LN-2003 14,664 / LN-2004 12,310
   — see "Principal definition" above.)
2. **Seed payment due dates used the 1st** — they now keep the start
   day of month (LN-2001 dues fall on the 25th), clamped to the days
   in the target month.
3. **Seed payment rows carried the post-grace amount in grace months**
   — grace months are now interest-only with `interest_only: true`
   (LN-2001 ETB 15,000 / LN-2002 12,000 / LN-2003 18,333 / LN-2004
   9,000), mirroring `create_loan` and the frontend's `loanPayments`.
   (Those were the gross-principal figures; after the Cycle 4
   financed rescale the grace interest-only amounts are LN-2001
   11,000 / LN-2002 9,000 / LN-2003 12,833 / LN-2004 9,000.)
   `monthly_payment` stays the post-grace figure.
4. **Seed loans LN-2002/2003/2004 had no sector, no grace years and a
   null disbursement stage** — all three now carry their sector,
   `grace_years: 1` and the frontend stage label. LN-2001's stage now
   names the full milestone split: `Tranche 1 of 3 disbursed
   (1 verified, 1 pending) — ETB 600,000 of ETB 1,500,000` (the
   gross-principal figure; after the Cycle 4 financed rescale it
   reads "ETB 600,000 of ETB 1,100,000"), and the
   milestone refresh produces the same format. A loan with no
   milestone rows keeps its descriptive stage label instead of being
   wiped to null.
5. **Seed applications had no milestones** — all six now carry the
   frontend milestone lists. ZT-1005's note no longer quotes the stale
   7–13% rate band. Four product descriptions were truncated vs the
   frontend and are now verbatim.
6. **New: grace-aware schedule** — `GET /api/loans/{id}/schedule`
   now returns the full `term_years × 12` amortisation schedule
   (interest-only grace months, then amortisation, with per-month
   principal / interest / balance and totals) alongside the stored
   instalment rows, so the loan book can show correct grace-month
   amounts. `POST /api/sizer/calculate` accepts `grace_years` and its
   totals include grace interest.

Side effect worth knowing: fixing LN-2001's due dates (Dec 1 → Dec 25)
moved its risk score from 15 to 0 — the Dec instalment is not past due
until Dec 25. LN-2004 still scores 90 / High. Tests: 44 → 62 passed
(`tests/test_cycle3.py`, 18 tests). OpenAPI unchanged: 89 operations,
71 paths (no new routes; the schedule endpoint and sizer fields were
extended in place).
