import json
from pathlib import Path

import pytest

from app.schema import ExtractedInvoice
from app.validate import abn_is_valid, check_abn, check_maths

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


def load(name: str) -> ExtractedInvoice:
    return ExtractedInvoice.model_validate_json((SAMPLES / f"{name}.expected.json").read_text())


@pytest.mark.parametrize("abn,ok", [
    ("51 824 753 556", True),   # ATO's published example ABN
    ("51824753556", True),
    ("51 824 753 565", False),  # swapped digits
    ("1234567890", False),      # 10 digits
    ("", False),
])
def test_abn_checksum(abn, ok):
    assert abn_is_valid(abn) is ok


def test_clean_invoice_passes():
    inv = load("1_sparky_clean")
    assert check_abn(inv).status == "pass"
    assert all(c.status == "pass" for c in check_maths(inv)), check_maths(inv)


def test_inclusive_with_gst_free_line_passes():
    inv = load("2_coastal_mixed_gst")
    checks = check_maths(inv)
    assert all(c.status == "pass" for c in checks), checks
    gst = next(c for c in checks if c.name == "GST = 10%")
    assert "GST-free" in gst.detail


def test_bad_abn_blocked():
    assert check_abn(load("3_metro_bad_abn")).status == "fail"


def test_wrong_gst_caught():
    inv = load("1_sparky_clean").model_copy(update={"gst_total": 80.00, "total": 809.70})
    gst = next(c for c in check_maths(inv) if c.name == "GST = 10%")
    assert gst.status == "fail"


def test_gst_charged_without_abn_fails():
    inv = load("1_sparky_clean").model_copy(update={"supplier_abn": None})
    assert check_abn(inv).status == "fail"


def test_line_arithmetic_caught():
    inv = load("1_sparky_clean")
    bad = inv.line_items[0].model_copy(update={"line_total": 387.00})
    inv = inv.model_copy(update={"line_items": [bad, *inv.line_items[1:]]})
    assert any(c.name == "Line arithmetic" and c.status == "fail" for c in check_maths(inv))
