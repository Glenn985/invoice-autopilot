"""Checks against the Australian Business Register (ABN Lookup) and the no-ABN withholding rule.

Only the ABN is sent to ABN Lookup, never the invoice.
"""
import json
import re
from datetime import date
from decimal import Decimal
from difflib import SequenceMatcher

import httpx

from . import config
from .schema import ExtractedInvoice
from .validate import Check, D, abn_digits, abn_is_valid, r2

URL = "https://abr.business.gov.au/json/AbnDetails.aspx"
WITHHOLDING_THRESHOLD = Decimal("75")  # ATO: more than $75 excluding GST ($82.50 with GST)
WITHHOLDING_RATE = Decimal("0.47")
CHECK_NAMES = {"No-ABN withholding", "ABN register", "ABN name", "GST registration"}
_NAME_NOISE = {"pty", "ltd", "limited", "proprietary", "the", "trustee", "for", "and", "inc", "incorporated", "co", "company"}


class Unavailable(Exception):
    pass


def _fetch(abn: str) -> dict:
    """Raw register entry. The service replies with JSONP: callback({...})"""
    try:
        r = httpx.get(URL, params={"abn": abn, "guid": config.ABN_LOOKUP_GUID, "callback": "callback"}, timeout=20)
    except httpx.HTTPError as e:
        raise Unavailable(f"could not reach ABN Lookup ({type(e).__name__})") from None
    m = re.fullmatch(r"\s*callback\((.*)\)\s*;?\s*", r.text, re.S)
    if r.status_code != 200 or not m:
        raise Unavailable(f"unexpected reply from ABN Lookup (HTTP {r.status_code})")
    try:
        return json.loads(m[1])
    except ValueError:
        raise Unavailable("unreadable reply from ABN Lookup") from None


def _norm(name: str) -> str:
    words = re.sub(r"[^a-z0-9 ]", " ", name.lower().replace("'", "")).split()
    return " ".join(sorted(w for w in words if w not in _NAME_NOISE))  # sorted: "SMITH, JOHN" = "John Smith"


def names_match(a: str, b: str) -> bool:
    a, b = _norm(a), _norm(b)
    return bool(a and b) and SequenceMatcher(None, a, b).ratio() >= 0.9


def check_withholding(inv: ExtractedInvoice) -> list[Check]:
    if abn_digits(inv.supplier_abn):
        return []
    ex_gst = r2(D(inv.total) - D(inv.gst_total))
    if ex_gst <= WITHHOLDING_THRESHOLD:
        return []
    held = r2(D(inv.total) * WITHHOLDING_RATE)
    return [Check("No-ABN withholding", "fail",
                  f"No ABN and ${ex_gst} before GST is over $75, so 47% (${held}) must generally be withheld for the ATO. "
                  "Ask the supplier for their ABN, or a 'Statement by a supplier' form if they are exempt.")]


def check_register(inv: ExtractedInvoice) -> list[Check]:
    abn = abn_digits(inv.supplier_abn)
    if not abn_is_valid(abn):
        return []  # missing or mistyped: already reported by the ABN check
    if not config.ABN_LOOKUP_GUID:
        return [Check("ABN register", "warn", "Not checked: ABN_LOOKUP_GUID is not set in .env.")]
    try:
        rec = _fetch(abn)
        message = rec.get("Message") or ""
        if re.search(r"no record|not a valid", message, re.I):
            return [Check("ABN register", "fail", f"ABN Lookup has no such ABN: {message}")]
        if message or rec.get("Abn") != abn:
            raise Unavailable(message or "ABN Lookup returned a different ABN")
    except Unavailable as e:
        return [Check("ABN register", "warn", f"Not checked: {e}.")]

    entity, since = rec.get("EntityName") or "", rec.get("AbnStatusEffectiveFrom") or "unknown date"
    out = []
    if rec.get("AbnStatus") == "Active":
        out.append(Check("ABN register", "pass", f"Active since {since}, registered to {entity}."))
    else:
        out.append(Check("ABN register", "fail", f"ABN is {rec.get('AbnStatus') or 'not active'} since {since} ({entity})."))

    names = [n for n in [entity, *(rec.get("BusinessName") or [])] if n]
    if any(names_match(inv.supplier_name, n) for n in names):
        out.append(Check("ABN name", "pass", f"'{inv.supplier_name}' matches the register."))
    else:
        # A warning, not a block: old trading names are legitimate but aren't in this data.
        out.append(Check("ABN name", "warn",
                         f"Invoice says '{inv.supplier_name}' but this ABN belongs to {' / '.join(names[:4]) or 'an unnamed entity'}. "
                         "Confirm with the supplier before approving."))

    if D(inv.gst_total) > 0:
        gst_from = rec.get("Gst")
        if not gst_from:
            out.append(Check("GST registration", "fail", "GST is charged but this supplier is not registered for GST."))
        elif _before(inv.invoice_date, gst_from):
            out.append(Check("GST registration", "fail",
                             f"GST is charged but the supplier only registered for GST on {gst_from}, after the invoice date."))
        else:
            out.append(Check("GST registration", "pass", f"Registered for GST since {gst_from}."))
    return out


def _before(a: str, b: str) -> bool:
    try:
        return date.fromisoformat(a) < date.fromisoformat(b)
    except ValueError:
        return False  # an unreadable invoice date is already blocked by the Dates check


def abn_checks(inv: ExtractedInvoice) -> list[Check]:
    return check_withholding(inv) + check_register(inv)
