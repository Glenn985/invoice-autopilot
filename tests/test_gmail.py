"""Gmail intake with Google's API faked."""
import base64
import importlib

import pytest

from .test_end_to_end import ROOT, env  # noqa: F401 - fixture


def b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


@pytest.fixture()
def mail(env, tmp_path, monkeypatch):  # noqa: F811
    pipeline, xc = env
    from app import config, gmail
    importlib.reload(gmail)
    pdf = (ROOT / "samples" / "1_sparky_clean.pdf").read_bytes()
    payload = {"headers": [{"name": "From", "value": "Sparky <a@example.com>"}, {"name": "Subject", "value": "Invoice"}],
               "parts": [
                   {"partId": "0", "mimeType": "text/plain", "filename": "", "body": {"data": b64(b"hi")}},
                   {"partId": "1", "mimeType": "message/rfc822", "filename": "", "body": {}, "parts": [
                       {"partId": "1.1", "mimeType": "application/octet-stream", "filename": "1_sparky_clean.pdf",
                        "body": {"attachmentId": "att"}}]},
                   {"partId": "2", "mimeType": "application/pdf", "filename": "fake.pdf", "body": {"data": b64(b"<html>")}},
               ]}

    def fake_get(path, **params):
        if path == "/messages":
            return {"messages": [{"id": "m1"}]}
        if path == "/messages/m1":
            return {"payload": payload}
        assert path == "/messages/m1/attachments/att"
        return {"data": b64(pdf)}

    monkeypatch.setattr(gmail, "_get", fake_get)
    return gmail, pipeline, xc


def test_email_invoice_waits_for_approval(mail):
    gmail, pipeline, xc = mail
    assert gmail.poll() == 1  # nested PDF found, fake PDF ignored
    [item] = pipeline.list_items()
    assert item["status"] == "pending"
    assert item["source"]["from"] == "Sparky <a@example.com>"
    assert xc._db()["invoices"] == []  # nothing in Xero before a person approves
    pipeline.approve(item["id"])
    assert xc._db()["invoices"][0]["Status"] == "DRAFT"


def test_same_email_imported_once(mail):
    gmail, pipeline, _ = mail
    assert gmail.poll() == 1
    assert gmail.poll() == 0
    assert len(pipeline.list_items()) == 1


def test_waits_when_xero_not_connected(mail, monkeypatch):
    gmail, pipeline, _ = mail
    monkeypatch.setattr(pipeline, "_xero_ready", lambda: False)
    gmail.check_now()
    assert gmail.last_result()["error"] and pipeline.list_items() == []
    monkeypatch.setattr(pipeline, "_xero_ready", lambda: True)
    assert gmail.poll() == 1


def test_abn_mismatch_blocked_at_approval_if_lookup_failed_earlier(mail):
    gmail, pipeline, xc = mail
    gmail.poll()
    [item] = pipeline.list_items()
    item["contact"] = None
    pipeline.save(item)
    db = xc._db()
    for c in db["contacts"]:
        c["TaxNumber"] = "51824753556"
    xc._put(db)
    with pytest.raises(RuntimeError, match="Possible fraud"):
        pipeline.approve(item["id"])
    assert pipeline.load(item["id"])["status"] == "blocked"
    assert xc._db()["invoices"] == []


def test_callback_rejects_unknown_state(mail):
    with pytest.raises(RuntimeError, match="Invalid or expired"):
        mail[0].handle_callback("code", "forged")
