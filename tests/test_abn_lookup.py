"""ABN register checks with the government service faked."""
import httpx
import pytest

from .test_end_to_end import env, run  # noqa: F401 - fixture
from .test_validate import load

INV = load("1_sparky_clean")
ABN = "29718074562"


@pytest.fixture()
def lookup(env, monkeypatch):  # noqa: F811
    from app import abn_lookup, config
    monkeypatch.setattr(config, "ABN_LOOKUP_GUID", "test")
    rec = {"Abn": ABN, "AbnStatus": "Active", "AbnStatusEffectiveFrom": "2010-01-01", "Message": "",
           "EntityName": "SPARKY ELECTRICAL SUPPLIES PTY. LTD.", "BusinessName": [], "Gst": "2010-01-01"}
    monkeypatch.setattr(abn_lookup, "_fetch", lambda abn: rec)
    return abn_lookup, rec


def result(mod, inv=INV):
    return {c.name: c.status for c in mod.abn_checks(inv)}


def test_good_supplier(lookup):
    assert result(lookup[0]) == {"ABN register": "pass", "ABN name": "pass", "GST registration": "pass"}


@pytest.mark.parametrize("change,name,status", [
    ({"AbnStatus": "Cancelled"}, "ABN register", "fail"),
    ({"Abn": "", "Message": "No records found"}, "ABN register", "fail"),
    ({"Abn": "", "Message": "The GUID entered is not recognised as a Registered Party"}, "ABN register", "warn"),
    ({"EntityName": "Someone Else Pty Ltd"}, "ABN name", "warn"),
    ({"EntityName": "Holdings Pty Ltd", "BusinessName": ["Sparky Electrical Supplies"]}, "ABN name", "pass"),
    ({"Gst": None}, "GST registration", "fail"),
    ({"Gst": "2099-01-01"}, "GST registration", "fail"),
])
def test_findings(lookup, change, name, status):
    lookup[1].update(change)
    assert result(lookup[0])[name] == status


def test_gst_registration_ignored_when_no_gst_charged(lookup):
    lookup[1]["Gst"] = None
    assert "GST registration" not in result(lookup[0], INV.model_copy(update={"gst_total": 0.0}))


@pytest.mark.parametrize("total,gst,blocked", [
    (82.50, 7.50, False), (82.51, 7.50, True), (75.00, 0.0, False), (80.00, 0.0, True)])
def test_withholding_threshold(lookup, total, gst, blocked):
    inv = INV.model_copy(update={"supplier_abn": None, "total": total, "gst_total": gst})
    assert (result(lookup[0], inv).get("No-ABN withholding") == "fail") is blocked


def test_jsonp_reply_parsed_and_outage_handled(env, monkeypatch):  # noqa: F811
    from app import abn_lookup
    monkeypatch.setattr(httpx, "get", lambda *a, **k: httpx.Response(200, text='callback({"Abn":"1"})'))
    assert abn_lookup._fetch("1") == {"Abn": "1"}

    def down(*a, **k):
        raise httpx.ConnectError("x")
    monkeypatch.setattr(httpx, "get", down)
    with pytest.raises(abn_lookup.Unavailable):
        abn_lookup._fetch("1")


def test_approval_rechecks_register(env, lookup):  # noqa: F811
    pipeline, xc = env
    item = run(pipeline, "1_sparky_clean")
    assert item["status"] == "pending"
    lookup[1]["EntityName"] = "Someone Else"
    with pytest.raises(RuntimeError, match="New warning"):  # must be seen first
        pipeline.approve(item["id"])
    assert pipeline.load(item["id"])["status"] == "pending"
    lookup[1]["AbnStatus"] = "Cancelled"
    with pytest.raises(RuntimeError, match="Blocked"):
        pipeline.approve(item["id"])
    assert pipeline.load(item["id"])["status"] == "blocked"
    assert xc._db()["invoices"] == []
