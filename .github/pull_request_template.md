## Summary

Without `OPENAI_API_KEY`, document uploads now use a local synthetic demo result instead of failing with HTTP 503. The API and UI clearly identify it as synthetic, not a real AI check. Configuring the key keeps the existing OpenAI validation path.

## What changed

- Added the synthetic fallback and exposed its validation mode and notice in API responses.
- Updated the companion frontend to display the demo notice to borrowers and officers.
- Updated document verification guidance and added tests for no-key and configured-provider behavior.

## How tested

- Backend: `.venv/bin/python -m pytest -q tests/test_documents.py` — 12 passed.
- Frontend: `npm test -- --runInBand src/lib/api.test.ts` — 38 passed.
- Frontend: `npx tsc --noEmit --incremental false` — passed.
- No live OpenAI requests were made.

## Linked issue

N/A

## Checklist

- [x] This PR contains exactly one feature or fix.
- [ ] Commits are small, logical, and focused.
- [x] No `.venv/`, `__pycache__/`, database, or generated files are committed.
