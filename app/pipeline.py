"""Inbox item lifecycle: received -> checked -> (approved -> in Xero) | rejected | blocked."""
import json
import tempfile
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import httpx

from . import config, store, xero_auth
from .abn_lookup import CHECK_NAMES, abn_checks
from .extract import extract
from .schema import ExtractedInvoice
from .validate import Check, abn_digits, as_dicts, blocking, record_in_ledger, run_checks
from .xero_client import bill_url, get_client, to_money

TAX_TYPE = {"taxable": "INPUT", "gst_free": "EXEMPTEXPENSES"}  # AU tax rate codes


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _item_key(item_id: str) -> str:
    return f"inbox/{item_id}.json"


def _pdf_key(item_id: str) -> str:
    return f"inbox/{item_id}.pdf"


def valid_id(item_id: str) -> bool:
    return item_id.isalnum() and len(item_id) <= 32


def load(item_id: str) -> dict:
    item = store.get_json(_item_key(item_id), {}) if valid_id(item_id) else {}
    if not item:
        raise FileNotFoundError(item_id)
    return item


def pdf_bytes(item_id: str) -> bytes | None:
    return store.get().get_bytes(_pdf_key(item_id)) if valid_id(item_id) else None


def save(item: dict) -> None:
    item["updated_at"] = _now()
    store.put_json(_item_key(item["id"]), item)


def list_items() -> list[dict]:
    # .meta.json files are left over from older versions of the app
    items = [store.get_json(k) for k in store.get().keys("inbox/") if k.endswith(".json") and not k.endswith(".meta.json")]
    return sorted((i for i in items if i.get("id")), key=lambda i: i.get("created_at", ""), reverse=True)


def _xero_ready() -> bool:
    return config.MOCK_XERO or xero_auth.status()["connected"]


# --------------------------------------------------------------------------- ingest
def ingest(pdf: bytes, original_name: str, source: dict | None = None) -> dict:
    """Receive and check an invoice, all in one go (email intake, tests, command line)."""
    return process(receive(pdf, original_name, source)["id"])


def receive(pdf: bytes, original_name: str, source: dict | None = None) -> dict:
    """Save the PDF and create the inbox item. Fast; the slow AI read happens in process()."""
    item_id = uuid.uuid4().hex[:10]
    store.get().put_bytes(_pdf_key(item_id), pdf)
    item = {"id": item_id, "original_name": original_name, "created_at": _now(), "status": "processing",
            "source": source or {"type": "upload"}}
    save(item)
    return item


def _extract(pdf: bytes, item_id: str, original_name: str) -> ExtractedInvoice:
    # The AI readers take a file path. The .meta.json lets MOCK_LLM find the sample's answer key.
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / f"{item_id}.pdf"
        path.write_bytes(pdf)
        path.with_suffix(".meta.json").write_text(json.dumps({"original_name": original_name}))
        return extract(path)


def process(item_id: str) -> dict:
    item = load(item_id)
    pdf = pdf_bytes(item_id)
    try:
        inv = _extract(pdf, item_id, item["original_name"])
    except Exception as e:  # noqa: BLE001
        item.update(status="error", error=f"Extraction failed: {e}")
        save(item)
        return item

    checks = run_checks(inv, pdf, item_id) + abn_checks(inv)
    contact = None
    if _xero_ready():
        try:
            xc = get_client()
            found = xc.find_contact(inv.supplier_name, inv.supplier_abn)
            if found:
                contact = {"id": found["ContactID"], "name": found["Name"], "matched": True}
                same_abn = abn_digits(found.get("TaxNumber")) == abn_digits(inv.supplier_abn)
                if inv.supplier_abn and found.get("TaxNumber") and not same_abn:
                    checks.append(Check("Supplier ABN vs Xero", "fail",
                                        f"Xero has ABN {found.get('TaxNumber')} for {found['Name']}, invoice shows {inv.supplier_abn}. Possible fraud or typo."))
                else:
                    checks.append(Check("Supplier in Xero", "pass", f"Matched existing contact '{found['Name']}'."))
                dup = xc.find_duplicate_bill(found["ContactID"], inv.invoice_number)
                checks.append(Check("Duplicate (Xero)", "fail" if dup else "pass",
                                    f"Bill {inv.invoice_number} already exists in Xero ({dup.get('Status')})." if dup
                                    else "No existing bill with this number for this supplier."))
            else:
                contact = {"id": None, "name": inv.supplier_name, "matched": False}
                checks.append(Check("Supplier in Xero", "warn",
                                    f"No contact matches '{inv.supplier_name}'. A new supplier will be created on approval."))
        except xero_auth.NotConnected:
            checks.append(Check("Xero", "warn", "Not connected to Xero; Xero duplicate check skipped."))
        except Exception as e:  # noqa: BLE001
            checks.append(Check("Xero", "warn", f"Xero lookup failed: {e}"))
    else:
        checks.append(Check("Xero", "warn", "Not connected to Xero; Xero duplicate check skipped."))

    item.update(
        extracted=inv.model_dump(),
        checks=as_dicts(checks),
        contact=contact,
        status="blocked" if blocking(checks) else "pending",
    )
    save(item)
    notify_slack(item)
    return item


# --------------------------------------------------------------------------- approve / reject
def build_bill(inv: ExtractedInvoice, contact_id: str) -> dict:
    lines = []
    for li in inv.line_items:
        lines.append({
            "Description": li.description,
            "Quantity": li.quantity,
            "UnitAmount": to_money(li.unit_price),
            "LineAmount": to_money(li.line_total),
            "AccountCode": config.XERO_DEFAULT_ACCOUNT_CODE,
            "TaxType": TAX_TYPE[li.gst_treatment],
        })
    bill = {
        "Type": "ACCPAY",
        "Contact": {"ContactID": contact_id},
        "InvoiceNumber": inv.invoice_number,  # shown as "Reference" on bills in Xero
        "Date": inv.invoice_date,
        "LineAmountTypes": "Inclusive" if inv.amounts_include_gst else "Exclusive",
        "LineItems": lines,
        "Status": "DRAFT",
        "CurrencyCode": inv.currency.upper(),
    }
    if inv.due_date:
        bill["DueDate"] = inv.due_date
    return bill


def _recheck_abn(item: dict, inv: ExtractedInvoice) -> None:
    """The register can change, or may have been unreachable when the invoice arrived."""
    old = [c for c in item["checks"] if c["name"] in CHECK_NAMES]
    new = as_dicts(abn_checks(inv))
    if new == old:
        return
    item["checks"] = [c for c in item["checks"] if c["name"] not in CHECK_NAMES] + new
    failed = [c for c in new if c["status"] == "fail"]
    if failed:
        item.update(status="blocked")
    save(item)
    if failed:
        raise RuntimeError("Blocked: " + " ".join(c["detail"] for c in failed))
    unseen = [c for c in new if c["status"] == "warn" and c not in old]
    if unseen:
        raise RuntimeError("Not sent to Xero yet. New warning: " + " ".join(c["detail"] for c in unseen)
                           + " Go back, review it, and approve again if you are happy.")


def approve(item_id: str, approver: str = "local-ui") -> dict:
    item = load(item_id)
    if item["status"] != "pending":
        raise RuntimeError(f"Item is {item['status']}, only pending items can be approved.")
    inv = ExtractedInvoice.model_validate(item["extracted"])
    _recheck_abn(item, inv)
    xc = get_client()

    contact = item.get("contact") or {}
    if not contact.get("id"):
        found = xc.find_contact(inv.supplier_name, inv.supplier_abn)
        if found and inv.supplier_abn and found.get("TaxNumber") \
                and abn_digits(found["TaxNumber"]) != abn_digits(inv.supplier_abn):
            # The check at ingest was skipped (e.g. Xero was unreachable), so do it here.
            detail = f"Xero has ABN {found['TaxNumber']} for {found['Name']}, invoice shows {inv.supplier_abn}. Possible fraud or typo."
            item.update(status="blocked")
            item["checks"].append({"name": "Supplier ABN vs Xero", "status": "fail", "detail": detail})
            save(item)
            raise RuntimeError(detail)
        c = found or xc.create_contact(inv.supplier_name, inv.supplier_abn, inv.supplier_email)
        contact = {"id": c["ContactID"], "name": c["Name"], "matched": bool(found), "created": not found}

    # re-check right before writing, in case it was entered meanwhile
    if xc.find_duplicate_bill(contact["id"], inv.invoice_number):
        item.update(status="blocked")
        item["checks"].append({"name": "Duplicate (Xero)", "status": "fail",
                               "detail": "Appeared in Xero after the item was checked."})
        save(item)
        raise RuntimeError("Duplicate found in Xero at approval time; blocked.")

    bill = xc.create_draft_bill(build_bill(inv, contact["id"]))
    fname = Path(item["original_name"]).name or f"{inv.invoice_number}.pdf"
    pdf = pdf_bytes(item_id)
    xc.attach_pdf(bill["InvoiceID"], fname, pdf)
    record_in_ledger(inv, pdf, item_id)

    note = None
    if "Total" in bill and abs(Decimal(str(bill["Total"])) - Decimal(str(inv.total))) > Decimal("0.01"):
        note = f"Xero total {bill['Total']} differs from invoice total {inv.total}; check rounding before approving in Xero."

    item.update(
        status="approved",
        contact=contact,
        approved_by=approver,
        approved_at=_now(),
        xero={"invoice_id": bill["InvoiceID"], "url": bill_url(bill["InvoiceID"]), "total": bill.get("Total"), "note": note},
    )
    save(item)
    return item


def reject(item_id: str, reason: str = "", who: str = "local-ui") -> dict:
    item = load(item_id)
    item.update(status="rejected", rejected_by=who, rejected_at=_now(), reject_reason=reason)
    save(item)
    return item


# --------------------------------------------------------------------------- slack
def notify_slack(item: dict) -> None:
    if not config.SLACK_WEBHOOK_URL or "extracted" not in item:
        return
    e = item["extracted"]
    fails = [c for c in item["checks"] if c["status"] == "fail"]
    warns = [c for c in item["checks"] if c["status"] == "warn"]
    head = ":no_entry: *Blocked*" if fails else ":inbox_tray: *Bill needs approval*"
    lines = [f"{head}: {e['supplier_name']} · {e['invoice_number']} · *${e['total']:,.2f}* inc GST"]
    for c in fails:
        lines.append(f":x: {c['name']}: {c['detail']}")
    for c in warns:
        lines.append(f":warning: {c['name']}: {c['detail']}")
    if not fails:
        lines.append(f":white_check_mark: {sum(c['status'] == 'pass' for c in item['checks'])} checks passed")
    url = f"{config.PUBLIC_BASE_URL}/review/{item['id']}"
    payload = {
        "text": lines[0],
        "blocks": [
            {"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(lines)}},
            {"type": "actions", "elements": [
                {"type": "button", "text": {"type": "plain_text", "text": "Review & approve"}, "url": url,
                 **({} if fails else {"style": "primary"})},
            ]},
        ],
    }
    try:
        httpx.post(config.SLACK_WEBHOOK_URL, json=payload, timeout=10)
    except Exception:  # noqa: BLE001 - notification is best-effort
        pass
