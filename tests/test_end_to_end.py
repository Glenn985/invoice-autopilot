"""Full flow against MockXero + MOCK_CLAUDE (answer-key extraction)."""
import importlib
import json
import os
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MOCK_XERO", "1")
    monkeypatch.setenv("MOCK_CLAUDE", "1")
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "")
    from app import config
    importlib.reload(config)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "INBOX_DIR", tmp_path / "inbox")
    monkeypatch.setattr(config, "LEDGER_FILE", tmp_path / "ledger.json")
    (tmp_path / "inbox").mkdir()
    from app import xero_client, extract, validate, pipeline
    for m in (xero_client, extract, validate, pipeline):
        importlib.reload(m)
    monkeypatch.setattr(xero_client.MockXero, "path", tmp_path / "mock_xero.json")
    # seed Sparky + Metro like seed.py does
    xc = xero_client.MockXero()
    for s in json.loads((ROOT / "samples" / "suppliers.json").read_text()):
        if "Coastal" not in s["name"]:
            xc.create_contact(s["name"], s["abn"], s["email"])
    return pipeline, xc


def run(pipeline, name):
    return pipeline.ingest((ROOT / "samples" / f"{name}.pdf").read_bytes(), f"{name}.pdf")


def test_flow(env):
    pipeline, xc = env

    a = run(pipeline, "1_sparky_clean")
    assert a["status"] == "pending" and a["contact"]["matched"]
    a = pipeline.approve(a["id"])
    assert a["status"] == "approved"
    bill = xc._db()["invoices"][0]
    assert bill["Type"] == "ACCPAY" and bill["Status"] == "DRAFT" and bill["LineAmountTypes"] == "Exclusive"
    assert bill["Attachments"][0]["FileName"] == "1_sparky_clean.pdf"

    b = run(pipeline, "2_coastal_mixed_gst")
    assert b["status"] == "pending" and not b["contact"]["matched"]
    b = pipeline.approve(b["id"])
    assert b["contact"]["created"]
    coastal = xc._db()["invoices"][1]
    assert coastal["LineAmountTypes"] == "Inclusive"
    assert [l["TaxType"] for l in coastal["LineItems"]] == ["INPUT", "INPUT", "EXEMPTEXPENSES"]

    c = run(pipeline, "3_metro_bad_abn")
    assert c["status"] == "blocked"
    failed = {x["name"] for x in c["checks"] if x["status"] == "fail"}
    assert "ABN" in failed and "Supplier ABN vs Xero" in failed
    with pytest.raises(RuntimeError):
        pipeline.approve(c["id"])

    d = run(pipeline, "1_sparky_clean")  # same PDF resent
    assert d["status"] == "blocked"
    failed = {x["name"] for x in d["checks"] if x["status"] == "fail"}
    assert {"Duplicate (local)", "Duplicate (Xero)"} <= failed
    assert len(xc._db()["invoices"]) == 2
