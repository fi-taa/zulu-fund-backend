# Document verification

Use synthetic files only. This is a demo with seeded credentials. Without `OPENAI_API_KEY`, uploads use a clearly labelled synthetic demo result and stay on the backend; this is not a real AI check. Configuring `OPENAI_API_KEY` explicitly enables the OpenAI path, which sends attachment contents and the required document label to OpenAI Responses with storage disabled in the request. Review data handling requirements before enabling it or using any sensitive files. AI checks readability, type and visible completeness including requested periods. It cannot establish authenticity, ownership or creditworthiness. The officer must inspect each file.

## Run locally

Use Python 3.12 and uv from the extracted backend directory. Back up existing SQLite files before upgrading. On first database initialization, the migration resets unsupported checkbox completions on undecided files and keeps closed history intact.

```sh
uv venv --python 3.12
uv pip install -r requirements.txt
cp .env.example .env
```

On PowerShell use Copy-Item .env.example .env. Set `OPENAI_API_KEY` in `.env` only when enabling the external AI path, and use a private random ZULU_FUND_AUTH_SECRET. Leave ZULU_FUND_REQUIRE_AUTH=1. The older AI_API_KEY and AI_BASE_URL fields are unrelated. ZULU_DOCUMENT_MODEL defaults to gpt-4.1-mini. Choose a model supporting PDF, image and structured inputs.

```sh
uv run --no-project --env-file .env python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Open the matching web client on port 3000. The local officer is officer.demo@zulufund.et with demo-pass. Without an AI key, valid uploads receive a synthetic result labelled as DEMO in the API and UI; the check is not a real AI review.

## API

Send the Bearer token from POST /api/auth/login. Start from /api/applications/{app_id}/documents/{doc_id}. Document operations require an active signed-in account even with optional demo authentication.

| Method | Suffix | Input and result |
| --- | --- | --- |
| PUT | /attachment | Raw application/pdf, image/jpeg or image/png body. For replacement add ?revision=current_revision. Returns the updated application. |
| GET | /attachment?revision=current_revision | Download current bytes with private no-store headers. |
| POST | /review | JSON with revision, decision (approve or reject) and note. Rejection requires a reason. Returns the updated application. |

A borrower can access attachments on applications created under their account. Officer-created applications link to an existing borrower by matching name and account email at creation. Older unlinked files are officer-managed. Appraisers cannot access attachment bytes or review. The old checkbox POST returns 409.

The server checks the file format, 8 MiB limit, 24 MP image limit and 25-page PDF limit. Configured AI validation is synchronous. Allow at least 90 seconds for provider responses. A synthetic demo result or AI pass stores pending_review; a failed check stores ai_failed. Officer rejection stores rejected. Replacement changes the revision and resets the review. Only an officer can move pending_review to approved. Only approved documents count toward readiness. Approved documents and decided files are locked. Stale reviews return 409. Model refusal, invalid output or provider outage leaves the prior record unchanged.

SQLite stores the latest attachment per request as a BLOB. Replacing or deleting removes the old active copy. Audit entries keep stage, revision, actor and note. Run a single worker with this demo store. Before production, replace demo identity and shared credentials, review authorization across the entire API, and add malware scanning, protected storage, retention controls and operational rate limits.

## Verification

```sh
uv run --no-project python -m pytest tests/test_documents.py -q
uv run --no-project python -m pytest -q
```

All 11 focused cases passed with synthetic inputs and mocked provider responses. No live provider call was made. Full suite result was 271 passed, 1 skipped and 8 failures also reproduced against the supplied backend. These cover pre-existing list payload differences for warnings, payments and milestones, CSV totals, duplicate booking behavior and a missing external scripts/smoke.sh. The baseline had eight additional obsolete route-count failures. Updated tests exercise the new routes and perform attachment upload and officer review before successful approvals.

## Response visibility

Only an active officer receives ai_reason and internal validation stages. Other callers receive submitted or replacement_required for pending_review or ai_failed, respectively. The non-sensitive validation_mode and validation_notice identify synthetic demo results for all callers. Officer decisions and review notes remain visible to the applicant. The audit API hides document events from non-officers, including historical records that may contain model output.
