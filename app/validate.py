"""Deterministic guardrails. Nothing reaches Xero unless every FAIL is clear.

All money maths is Decimal; floats from the model are converted via str().
"""
import hashlib
import json
import re
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from . import config
from .schema import ExtractedInvoice

CENT = Decimal("0.01")
GST_RATE = Decimal("0.10")
ABN_WEIGHTS = (10, 1, 3, 5, 7, 9, 11, 13, 15, 17, 19)


@dataclass
class Check:
    name: str
    status: str  # "pass" | "warn" | "fail"
    detail: str


def D(x) -> Decimal:
    return Decimal(str(x))


def r2(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------- ABN
def abn_digits(abn: str | None) -> str:
    return re.sub(r"\D", "", abn or "")


def abn_is_valid(abn: str | None) -> bool:
    """ATO algorithm: subtract 1 from the first digit, weight, sum, divisible by 89."""
    d = abn_digits(abn)
    if len(d) != 11 or d[0] == "0":
        return False
    nums = [int(c) for c in d]
    nums[0] -= 1
    return sum(n * w for n, w in zip(nums, ABN_WEIGHTS)) % 89 == 0


def check_abn(inv: ExtractedInvoice) -> Check:
    if not inv.supplier_abn:
        if D(inv.gst_total) > 0:
            return Check("ABN", "fail", "GST is charged but no ABN is shown; you can't claim the GST credit.")
        return Check("ABN", "warn", "No ABN on invoice (no GST charged).")
    d = abn_digits(inv.supplier_abn)
    if len(d) != 11:
        return Check("ABN", "fail", f"'{inv.supplier_abn}' is {len(d)} digits, ABNs have 11.")
    if not abn_is_valid(d):
        return Check("ABN", "fail", f"{inv.supplier_abn} fails the ATO checksum. Likely a typo on the invoice or a misread.")
    return Check("ABN", "pass", f"{d[:2]} {d[2:5]} {d[5:8]} {d[8:]} passes the ATO checksum.")


# ---------------------------------------------------------------- GST / totals
def check_maths(inv: ExtractedInvoice) -> list[Check]:
    out: list[Check] = []
    n = len(inv.line_items)
    tol = r2(Decimal("0.01") * max(n, 2))  # allow per-line rounding

    if n == 0:
        return [Check("Line items", "fail", "No line items found.")]

    bad_lines = []
    for i, li in enumerate(inv.line_items, 1):
        if abs(r2(D(li.quantity) * D(li.unit_price)) - D(li.line_total)) > CENT:
            bad_lines.append(f"line {i}: {li.quantity} x {li.unit_price} != {li.line_total}")
    out.append(Check("Line arithmetic", "fail" if bad_lines else "pass",
                     "; ".join(bad_lines) or f"All {n} lines: qty x price = amount."))

    lines_sum = sum((D(li.line_total) for li in inv.line_items), Decimal(0))
    taxable = sum((D(li.line_total) for li in inv.line_items if li.gst_treatment == "taxable"), Decimal(0))
    gst, subtotal, total = r2(D(inv.gst_total)), r2(D(inv.subtotal)), r2(D(inv.total))
    lines_sum, taxable = r2(lines_sum), r2(taxable)

    if inv.amounts_include_gst:
        expected_gst = r2(taxable / 11)
        sum_ok = abs(lines_sum - total) <= tol
        out.append(Check("Lines = total", "pass" if sum_ok else "fail",
                         f"Lines (inc GST) {lines_sum} vs total {total}."))
    else:
        expected_gst = r2(taxable * GST_RATE)
        sum_ok = abs(lines_sum - subtotal) <= tol
        out.append(Check("Lines = subtotal", "pass" if sum_ok else "fail",
                         f"Lines (ex GST) {lines_sum} vs subtotal {subtotal}."))
        add_ok = abs(subtotal + gst - total) <= CENT
        out.append(Check("Subtotal + GST = total", "pass" if add_ok else "fail",
                         f"{subtotal} + {gst} = {subtotal + gst} vs total {total}."))

    gst_ok = abs(expected_gst - gst) <= tol
    free = n - sum(1 for li in inv.line_items if li.gst_treatment == "taxable")
    note = f" ({free} GST-free line{'s' if free != 1 else ''} excluded)" if free else ""
    out.append(Check("GST = 10%", "pass" if gst_ok else "fail",
                     f"Expected GST {expected_gst} on taxable {taxable}{note}; invoice shows {gst}."))

    if total >= Decimal("82.50") and D(inv.gst_total) > 0 and not inv.is_tax_invoice:
        out.append(Check("Tax invoice", "warn", "GST charged but document isn't titled 'Tax Invoice'."))
    return out


# ---------------------------------------------------------------- dates / misc
def check_dates(inv: ExtractedInvoice) -> Check:
    try:
        d = date.fromisoformat(inv.invoice_date)
    except ValueError:
        return Check("Dates", "fail", f"Unreadable invoice date '{inv.invoice_date}'.")
    if d > date.today() + timedelta(days=1):
        return Check("Dates", "fail", f"Invoice date {d} is in the future.")
    if inv.due_date:
        try:
            due = date.fromisoformat(inv.due_date)
        except ValueError:
            return Check("Dates", "fail", f"Unreadable due date '{inv.due_date}'.")
        if due < d:
            return Check("Dates", "fail", f"Due {due} is before invoice date {d}.")
    if d < date.today() - timedelta(days=365):
        return Check("Dates", "warn", f"Invoice is over a year old ({d}).")
    return Check("Dates", "pass", f"Dated {d}" + (f", due {inv.due_date}." if inv.due_date else ", no due date."))


def check_currency(inv: ExtractedInvoice) -> Check:
    if inv.currency.upper() != "AUD":
        return Check("Currency", "warn", f"Currency is {inv.currency}, not AUD.")
    return Check("Currency", "pass", "AUD.")


def check_confidence(inv: ExtractedInvoice) -> Check:
    if inv.confidence == "low":
        return Check("Read confidence", "fail", f"Model is not confident: {inv.extraction_notes or 'no notes'}")
    if inv.confidence == "medium" or inv.extraction_notes:
        return Check("Read confidence", "warn", inv.extraction_notes or "Medium confidence.")
    return Check("Read confidence", "pass", "High confidence, nothing flagged.")


# ---------------------------------------------------------------- duplicates
def _ledger() -> dict:
    if config.LEDGER_FILE.exists():
        return json.loads(config.LEDGER_FILE.read_text())
    return {"keys": {}, "hashes": {}}


def dup_key(inv: ExtractedInvoice) -> str:
    who = abn_digits(inv.supplier_abn) or inv.supplier_name.strip().lower()
    num = re.sub(r"[\s\-#]", "", inv.invoice_number).upper()
    return f"{who}|{num}"


def check_duplicate_local(inv: ExtractedInvoice, pdf_bytes: bytes, item_id: str) -> Check:
    led = _ledger()
    h = hashlib.sha256(pdf_bytes).hexdigest()
    prior = led["hashes"].get(h)
    if prior and prior != item_id:
        return Check("Duplicate (local)", "fail", f"Exact same PDF was already processed as item {prior}.")
    prior = led["keys"].get(dup_key(inv))
    if prior and prior != item_id:
        return Check("Duplicate (local)", "fail",
                     f"Invoice {inv.invoice_number} from this supplier was already processed as item {prior}.")
    return Check("Duplicate (local)", "pass", "Not seen before.")


def record_in_ledger(inv: ExtractedInvoice, pdf_bytes: bytes, item_id: str) -> None:
    led = _ledger()
    led["hashes"][hashlib.sha256(pdf_bytes).hexdigest()] = item_id
    led["keys"][dup_key(inv)] = item_id
    config.LEDGER_FILE.write_text(json.dumps(led, indent=2))


# ---------------------------------------------------------------- run all
def run_checks(inv: ExtractedInvoice, pdf_bytes: bytes, item_id: str) -> list[Check]:
    return [
        check_abn(inv),
        *check_maths(inv),
        check_dates(inv),
        check_currency(inv),
        check_confidence(inv),
        check_duplicate_local(inv, pdf_bytes, item_id),
    ]


def blocking(checks: list[Check]) -> bool:
    return any(c.status == "fail" for c in checks)


def as_dicts(checks: list[Check]) -> list[dict]:
    return [asdict(c) for c in checks]
