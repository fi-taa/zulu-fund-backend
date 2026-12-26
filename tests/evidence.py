"""Synthetic evidence setup for loan and workflow regression tests."""
from io import BytesIO
from unittest.mock import patch

from PIL import Image

from zulufund import store, document_ai
from zulufund.security import create_token


def auth(uid="USR-01"):
    return {"Authorization": "Bearer " + create_token(store.get_user(uid))}


def png():
    data = BytesIO()
    Image.new("RGB", (80, 80), "white").save(data, "PNG")
    return data.getvalue()


def verify(client, app_id, doc_id, note=""):
    path = f"/api/applications/{app_id}/documents/{doc_id}"
    passed = document_ai.Result(readable=True, correct_type=True, complete=True, reason="Test pass")
    headers = auth()
    with patch.object(document_ai, "validate", return_value=passed):
        upload = client.put(path + "/attachment", content=png(),
                            headers={**headers, "Content-Type": "image/png"})
    assert upload.status_code == 200, upload.text
    doc = next(d for d in upload.json()["application"]["documents"] if d["id"] == doc_id)
    return client.post(path + "/review", headers=headers,
                       json={"revision": doc["revision"], "decision": "approve", "note": note})


def verify_all(client, app_id):
    for doc in store.get_application(app_id).documents:
        if not doc.complete:
            r = verify(client, app_id, doc.id)
            assert r.status_code == 200, r.text
