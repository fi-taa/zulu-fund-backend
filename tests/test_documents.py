import os
os.environ["ZULU_FUND_DB"] = ":memory:"

from io import BytesIO
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from main import app
from zulufund import store, document_ai as ai
from tests.evidence import auth, png, verify_all

client = TestClient(app)


@pytest.fixture(autouse=True)
def clean():
    store.reset_demo()


def submit(path, ok=True, revision="", uid="USR-01"):
    result = ai.Result(readable=True, correct_type=ok, complete=True, reason="Checked")
    with patch.object(ai, "validate", return_value=result):
        response = client.put(path + "/attachment", params={"revision": revision},
                              headers={**auth(uid), "Content-Type": "image/png"}, content=png())
    assert response.status_code == 200, response.text
    return response.json()["application"]["documents"][0]


def review(path, revision, decision="approve", uid="USR-01", note=""):
    return client.post(path + "/review", headers=auth(uid),
                       json=dict(revision=revision, decision=decision, note=note))


def test_required_documents_and_decision():
    base = "/api/applications/ZT-1001"
    decision = {"outcome": "Approved", "note": "Reviewed all requirements"}
    assert client.post(base + "/documents", json={"document_id": "id"}).status_code == 409
    assert client.post(base + "/decision", headers=auth(), json=decision).status_code == 422
    verify_all(client, "ZT-1001")
    assert store.get_application("ZT-1001").status == "Ready to decide"
    assert client.post(base + "/decision", headers=auth(), json=decision).status_code == 201
    doc = store.get_application("ZT-1001").documents[0]
    assert review(base + "/documents/id", doc.revision).status_code == 409


def test_failed_replaced_and_reviewed():
    path = "/api/applications/ZT-1001/documents/id"
    first = submit(path, False)
    assert first["stage"] == "ai_failed" and not first["complete"]
    assert review(path, first["revision"]).status_code == 409
    second = submit(path, True, first["revision"])
    assert second["stage"] == "pending_review" and not second["complete"]
    assert review(path, first["revision"]).status_code == 409
    assert review(path, second["revision"], "reject").status_code == 422
    rejected = review(path, second["revision"], "reject", note="Wrong person")
    assert rejected.json()["application"]["documents"][0]["stage"] == "rejected"
    assert review(path, second["revision"]).status_code == 409
    third = submit(path, True, second["revision"])
    approved = review(path, third["revision"]).json()["application"]["documents"][0]
    assert approved["complete"] and approved["reviewed_by"] == "Sara Bekele"
    assert not approved["review_note"] and approved["reviewed_at"]
    assert review(path, third["revision"]).status_code == 409


def test_ownership_and_review_roles():
    app_id = client.post("/api/applications", headers=auth("USR-03"), json={
        "applicant_name": "Abebe Tesfaye", "requested_amount": 100, "monthly_income": 50,
        "property_value": 200, "term_years": 3, "annual_rate_pct": 8}).json()["application"]["id"]
    path = f"/api/applications/{app_id}/documents/id"
    doc = submit(path, uid="USR-03")
    assert review(path, doc["revision"], uid="USR-03").status_code == 403
    assert review(path, doc["revision"], uid="USR-02").status_code == 403
    assert client.post(path + "/review", json={"revision": doc["revision"], "decision":"approve"}).status_code == 401
    url = path + "/attachment?revision=" + doc["revision"]
    assert client.get(url).status_code == 401
    assert client.get(url, headers=auth("USR-02")).status_code == 403
    assert client.get(url, headers=auth()).content == png()
    assert client.get(url, headers=auth("USR-03")).content == png()
    assert client.get("/api/applications/ZT-1002/documents/id/attachment?revision=x",
                      headers=auth("USR-03")).status_code == 403


@pytest.mark.parametrize("mime,data,status", [
    ("image/png", b"fake", 422), ("application/pdf", b"fake", 422),
    ("image/jpeg", png(), 422), ("text/html", b"fake", 415),
    ("image/png", b"a" * (ai.LIMIT+1), 413)])
def test_invalid_files(mime, data, status):
    with patch.object(ai, "validate") as validate:
        response = client.put("/api/applications/ZT-1001/documents/id/attachment",
                              content=data, headers={**auth(), "Content-Type": mime})
        assert response.status_code == status
        validate.assert_not_called()


def test_outage_no_approval(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    url = "/api/applications/ZT-1001/documents/id/attachment"
    headers = {**auth(), "Content-Type": "image/png"}
    with patch.object(ai.httpx, "post", side_effect=httpx.TimeoutException("test")):
        assert client.put(url, content=png(), headers=headers).status_code == 503
    assert not store.get_application("ZT-1001").documents[0].revision


def test_no_key_runs_labeled_synthetic_demo(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    borrower = auth("USR-03")
    created = client.post("/api/applications", headers=borrower, json={
        "applicant_name": "Abebe Tesfaye", "requested_amount": 100, "monthly_income": 50,
        "property_value": 200, "term_years": 3, "annual_rate_pct": 8})
    app_id = created.json()["application"]["id"]
    url = f"/api/applications/{app_id}/documents/id/attachment"

    with patch.object(ai.httpx, "post") as provider:
        response = client.put(url, content=png(), headers={**borrower, "Content-Type": "image/png"})

    assert response.status_code == 200, response.text
    provider.assert_not_called()
    doc = next(d for d in response.json()["application"]["documents"] if d["id"] == "id")
    assert doc["validation_mode"] == "synthetic_demo"
    assert doc["validation_notice"] == ai.DEMO_NOTICE
    assert "ai_reason" not in doc
    officer_doc = next(d for d in client.get(f"/api/applications/{app_id}", headers=auth())
                       .json()["application"]["documents"] if d["id"] == "id")
    assert officer_doc["ai_reason"] == ai.DEMO_NOTICE


def test_provider_pdf_and_malformed_response(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    stream = BytesIO()
    pdf = PdfWriter()
    pdf.add_blank_page(width=100, height=100)
    pdf.write(stream)
    data = stream.getvalue()
    ai.check_file(data, "application/pdf")
    with patch.object(ai.httpx, "post") as call:
        part = {"type":"output_text", "text":'{"readable":true,"correct_type":true,"complete":true,"reason":"Clear"}'}
        call.return_value.json.return_value = {"status":"completed","output":[{"type":"message","content":[part]}]}
        result = ai.validate(data, "application/pdf", "ID")
        assert result.passed and result.validation_mode == "openai"
        assert call.call_args.kwargs["json"]["input"][0]["content"][1]["file_data"].startswith("data:application/pdf;base64,")
        part["text"] = '{"complete":"yes"}'
        with pytest.raises(Exception) as exc:
            ai.validate(data, "application/pdf", "ID")
        assert exc.value.status_code == 503


def test_only_officers_see_analysis_and_internal_events():
    borrower = auth("USR-03")
    app_id = client.post("/api/applications", headers=borrower, json={
        "applicant_name": "Abebe Tesfaye", "requested_amount": 100, "monthly_income": 50,
        "property_value": 200, "term_years": 3, "annual_rate_pct": 8}).json()["application"]["id"]
    base = f"/api/applications/{app_id}"
    doc = submit(base + "/documents/id", uid="USR-03")
    assert doc["stage"] == "submitted" and "ai_reason" not in doc
    submit(base + "/documents/income", False, uid="USR-03")
    officer = client.get(base, headers=auth()).json()["application"]["documents"]
    assert officer[0]["ai_reason"] == "Checked" and officer[1]["stage"] == "ai_failed"
    event = client.get(base + "/audit", headers=auth()).json()["audit_log"][0]
    assert event["note"] == "Checked"
    for headers in [borrower, auth("USR-02"), {}]:
        for url in ["/api/applications", base, base + "/audit", "/api/audit-log"]:
            result = client.get(url, headers=headers)
            assert result.status_code == 200
            for private in ["ai_reason", "ai_failed", "pending_review", "Checked"]:
                assert private not in result.text
        assert client.get("/api/audit-log/" + event["id"], headers=headers).status_code == 404
    assert review(base + "/documents/id", doc["revision"]).status_code == 200
    public = client.get(base, headers=borrower).json()["application"]["documents"]
    assert public[0]["stage"] == "approved" and "ai_reason" not in public[0]
    assert public[1]["stage"] == "replacement_required"
