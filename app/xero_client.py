"""Thin Xero Accounting API client for suppliers, draft bills and attachments.

MockXero implements the same interface against a local JSON file so the whole
flow can be demoed (and tested) without a Xero connection.
"""
import json
import re
import time
import uuid
from decimal import Decimal
from urllib.parse import quote

import httpx

from . import config, xero_auth

API = "https://api.xero.com/api.xro/2.0"
LIVE_STATUSES = "DRAFT,SUBMITTED,AUTHORISED,PAID"


def bill_url(invoice_id: str) -> str:
    return f"https://go.xero.com/AccountsPayable/Edit.aspx?InvoiceID={invoice_id}"


def _abn_digits(abn: str | None) -> str:
    return re.sub(r"\D", "", abn or "")


class XeroClient:
    def _request(self, method: str, path: str, **kw) -> httpx.Response:
        for attempt in range(3):
            token, tenant = xero_auth.get_session()
            headers = {
                "Authorization": f"Bearer {token}",
                "Xero-tenant-id": tenant,
                "Accept": "application/json",
                **kw.pop("headers", {}),
            }
            r = httpx.request(method, API + path, headers=headers, timeout=60, **kw)
            if r.status_code == 429 and attempt < 2:
                time.sleep(min(int(r.headers.get("Retry-After", "5")), 60))
                continue
            if r.status_code >= 400:
                raise RuntimeError(f"Xero {method} {path} -> {r.status_code}: {r.text[:800]}")
            return r
        raise RuntimeError("Xero rate limit: retries exhausted")

    # ---------- contacts
    def find_contact(self, name: str, abn: str | None) -> dict | None:
        digits = _abn_digits(abn)
        if len(digits) == 11:
            spaced = f"{digits[:2]} {digits[2:5]} {digits[5:8]} {digits[8:]}"
            for value in (digits, spaced):  # some orgs store the ABN with spaces
                try:
                    r = self._request("GET", "/Contacts", params={"where": f'TaxNumber=="{value}"'})
                except RuntimeError:
                    break  # filter not accepted: fall back to name match
                hits = r.json().get("Contacts", [])
                if hits:
                    return hits[0]
        safe = name.replace('"', "")
        r = self._request("GET", "/Contacts", params={"where": f'Name=="{safe}"'})
        hits = r.json().get("Contacts", [])
        return hits[0] if hits else None

    def create_contact(self, name: str, abn: str | None, email: str | None) -> dict:
        body = {"Contacts": [{
            "Name": name,
            "TaxNumber": _abn_digits(abn) or None,
            "EmailAddress": email or None,
            "IsSupplier": True,
        }]}
        r = self._request("POST", "/Contacts", json=body)
        return r.json()["Contacts"][0]

    # ---------- bills
    def find_duplicate_bill(self, contact_id: str, invoice_number: str) -> dict | None:
        r = self._request("GET", "/Invoices", params={
            "ContactIDs": contact_id,
            "InvoiceNumbers": invoice_number,
            "Statuses": LIVE_STATUSES,
            "where": 'Type=="ACCPAY"',
        })
        hits = r.json().get("Invoices", [])
        return hits[0] if hits else None

    def create_draft_bill(self, payload: dict) -> dict:
        r = self._request("POST", "/Invoices", json={"Invoices": [payload]})
        inv = r.json()["Invoices"][0]
        if inv.get("HasErrors") or inv.get("ValidationErrors"):
            raise RuntimeError(f"Xero rejected bill: {inv.get('ValidationErrors')}")
        return inv

    def attach_pdf(self, invoice_id: str, filename: str, pdf: bytes) -> dict:
        r = self._request(
            "PUT", f"/Invoices/{invoice_id}/Attachments/{quote(filename)}",
            content=pdf, headers={"Content-Type": "application/pdf"},
        )
        return r.json()["Attachments"][0]


class MockXero:
    """Same interface, backed by data/mock_xero.json."""
    path = config.DATA_DIR / "mock_xero.json"

    def _db(self) -> dict:
        if self.path.exists():
            return json.loads(self.path.read_text())
        return {"contacts": [], "invoices": []}

    def _put(self, db: dict) -> None:
        self.path.write_text(json.dumps(db, indent=2, default=str))

    def find_contact(self, name, abn):
        digits = _abn_digits(abn)
        for c in self._db()["contacts"]:
            if (digits and c.get("TaxNumber") == digits) or c["Name"].lower() == name.lower():
                return c
        return None

    def create_contact(self, name, abn, email):
        db = self._db()
        c = {"ContactID": str(uuid.uuid4()), "Name": name, "TaxNumber": _abn_digits(abn), "EmailAddress": email}
        db["contacts"].append(c)
        self._put(db)
        return c

    def find_duplicate_bill(self, contact_id, invoice_number):
        for i in self._db()["invoices"]:
            if i["Contact"]["ContactID"] == contact_id and i["InvoiceNumber"] == invoice_number:
                return i
        return None

    def create_draft_bill(self, payload):
        db = self._db()
        inv = {**payload, "InvoiceID": str(uuid.uuid4()), "Attachments": []}
        db["invoices"].append(inv)
        self._put(db)
        return inv

    def attach_pdf(self, invoice_id, filename, pdf):
        db = self._db()
        for i in db["invoices"]:
            if i["InvoiceID"] == invoice_id:
                i["Attachments"].append({"FileName": filename, "ContentLength": len(pdf)})
        self._put(db)
        return {"FileName": filename}


def get_client():
    return MockXero() if config.MOCK_XERO else XeroClient()


def to_money(x) -> str:
    return str(Decimal(str(x)).quantize(Decimal("0.01")))
