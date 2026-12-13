"""Generate 3 realistic (fictional) Australian supplier tax invoices.

  1_sparky_clean.pdf      clean, GST-exclusive pricing        -> should pass
  2_coastal_mixed_gst.pdf GST-inclusive, one GST-free line     -> should pass (tests GST-free maths)
  3_metro_bad_abn.pdf     ABN has a typo                        -> should be BLOCKED

Also writes <name>.expected.json (answer key, used by tests and MOCK_CLAUDE)
and suppliers.json (correct supplier details for seed.py).

All businesses, addresses and ABNs are invented. ABNs are generated to pass
(or deliberately fail) the ATO checksum.
"""
import json
import random
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from app.validate import abn_is_valid

OUT = Path(__file__).parent / "samples"
OUT.mkdir(exist_ok=True)


def make_abn(seed: int) -> str:
    rnd = random.Random(seed)
    while True:
        d = str(rnd.randint(1, 9)) + "".join(str(rnd.randint(0, 9)) for _ in range(10))
        if abn_is_valid(d):
            return d


def fmt_abn(d: str) -> str:
    return f"{d[:2]} {d[2:5]} {d[5:8]} {d[8:]}"


def typo(d: str) -> str:
    """Swap two adjacent digits (a classic transcription error) until checksum fails."""
    for i in range(10, 1, -1):
        t = d[:i - 1] + d[i] + d[i - 1] + d[i + 1:]
        if t != d and not abn_is_valid(t):
            return t
    raise ValueError


BILL_TO = ["Bright Spark Electrical Services", "14 Harbour Rd", "Newcastle NSW 2300"]

INVOICES = [
    {
        "file": "1_sparky_clean",
        "supplier": "Sparky Electrical Supplies Pty Ltd",
        "address": ["Unit 3, 88 Industrial Dr", "Mayfield West NSW 2304"],
        "email": "accounts@sparkysupplies.example",
        "abn_seed": 101, "abn_typo": False,
        "number": "INV-10482", "date": "2026-12-01", "due": "2026-12-31",
        "inclusive": False,
        "lines": [
            ("TPS cable 2.5mm twin & earth, 100m roll", 2, "189.00", "taxable"),
            ("Double power point, white, 10A", 10, "14.50", "taxable"),
            ("RCD safety switch, 2-pole 40A 30mA", 3, "68.90", "taxable"),
        ],
    },
    {
        "file": "2_coastal_mixed_gst",
        "supplier": "Coastal Plumbing Wholesale",
        "address": ["21 Pacific Hwy", "Charlestown NSW 2290"],
        "email": "ar@coastalplumbing.example",
        "abn_seed": 202, "abn_typo": False,
        "number": "CPW-55821", "date": "2026-12-03", "due": "2026-12-17",
        "inclusive": True,
        "lines": [
            ("Copper pipe 15mm type B, 6m length", 8, "42.90", "taxable"),
            ("Hot water tempering valve 15mm", 1, "187.00", "taxable"),
            ("Bottled drinking water 24 x 600ml (site)", 2, "15.50", "gst_free"),
        ],
    },
    {
        "file": "3_metro_bad_abn",
        "supplier": "Metro Timber & Hardware",
        "address": ["5 Mill St", "Cardiff NSW 2285"],
        "email": "invoices@metrotimber.example",
        "abn_seed": 303, "abn_typo": True,
        "number": "MTH-2291", "date": "2026-12-05", "due": "2027-01-05",
        "inclusive": False,
        "lines": [
            ("Treated pine 90x45 H3, 5.4m", 24, "12.80", "taxable"),
            ("Decking screws 10g x 50mm, box 500", 4, "38.50", "taxable"),
        ],
    },
]


def money(x: float) -> str:
    return f"${x:,.2f}"


def au_date(iso: str) -> str:
    y, m, d = iso.split("-")
    return f"{d}/{m}/{y}"


def build(spec: dict) -> tuple[dict, dict]:
    real_abn = make_abn(spec["abn_seed"])
    printed_abn = typo(real_abn) if spec["abn_typo"] else real_abn

    lines = []
    for desc, qty, unit, treat in spec["lines"]:
        total = round(qty * float(unit), 2)
        lines.append({"description": desc, "quantity": qty, "unit_price": float(unit),
                      "line_total": total, "gst_treatment": treat})
    line_sum = round(sum(l["line_total"] for l in lines), 2)
    taxable = sum(l["line_total"] for l in lines if l["gst_treatment"] == "taxable")
    if spec["inclusive"]:
        gst = round(taxable / 11, 2)
        subtotal, total = line_sum, line_sum
    else:
        gst = round(taxable * 0.10, 2)
        subtotal, total = line_sum, round(line_sum + gst, 2)

    # ---- draw PDF
    path = OUT / f"{spec['file']}.pdf"
    c = canvas.Canvas(str(path), pagesize=A4)
    W, H = A4
    navy = colors.HexColor("#1F3A5F")

    c.setFillColor(navy)
    c.rect(0, H - 38 * mm, W, 38 * mm, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 18)
    c.drawString(18 * mm, H - 18 * mm, spec["supplier"])
    c.setFont("Helvetica", 9)
    c.drawString(18 * mm, H - 25 * mm, "  |  ".join(spec["address"]))
    c.drawString(18 * mm, H - 31 * mm, f"ABN {fmt_abn(printed_abn)}   |   {spec['email']}")
    c.setFont("Helvetica-Bold", 20)
    c.drawRightString(W - 18 * mm, H - 20 * mm, "TAX INVOICE")

    c.setFillColor(colors.black)
    y = H - 52 * mm
    c.setFont("Helvetica-Bold", 9)
    c.drawString(18 * mm, y, "BILL TO")
    c.setFont("Helvetica", 10)
    for i, ln in enumerate(BILL_TO):
        c.drawString(18 * mm, y - (5 + 5 * i) * mm, ln)

    meta = [("Invoice No.", spec["number"]), ("Invoice Date", au_date(spec["date"])),
            ("Due Date", au_date(spec["due"])), ("Terms", "Strictly as per due date")]
    for i, (k, v) in enumerate(meta):
        c.setFont("Helvetica-Bold", 9)
        c.drawString(120 * mm, y - 5 * i * mm, k)
        c.setFont("Helvetica", 10)
        c.drawString(150 * mm, y - 5 * i * mm, v)

    # table
    y = H - 85 * mm
    price_hdr = "Unit (inc GST)" if spec["inclusive"] else "Unit (ex GST)"
    amt_hdr = "Amount (inc GST)" if spec["inclusive"] else "Amount (ex GST)"
    c.setFillColor(colors.HexColor("#E8EEF5"))
    c.rect(18 * mm, y - 2 * mm, W - 36 * mm, 8 * mm, fill=1, stroke=0)
    c.setFillColor(colors.black)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(20 * mm, y + 1 * mm, "Description")
    c.drawRightString(125 * mm, y + 1 * mm, "Qty")
    c.drawRightString(155 * mm, y + 1 * mm, price_hdr)
    c.drawRightString(W - 20 * mm, y + 1 * mm, amt_hdr)
    c.setFont("Helvetica", 10)
    for l in lines:
        y -= 9 * mm
        desc = l["description"] + (" *" if l["gst_treatment"] == "gst_free" else "")
        c.drawString(20 * mm, y, desc)
        c.drawRightString(125 * mm, y, str(l["quantity"]))
        c.drawRightString(155 * mm, y, money(l["unit_price"]))
        c.drawRightString(W - 20 * mm, y, money(l["line_total"]))
    y -= 5 * mm
    c.setStrokeColor(colors.HexColor("#BBBBBB"))
    c.line(18 * mm, y, W - 18 * mm, y)

    # totals
    y -= 9 * mm
    if spec["inclusive"]:
        rows = [("Total (inc GST)", total, True), ("Includes GST of", gst, False)]
    else:
        rows = [("Subtotal (ex GST)", subtotal, False), ("GST (10%)", gst, False), ("TOTAL (inc GST)", total, True)]
    for label, val, bold in rows:
        c.setFont("Helvetica-Bold" if bold else "Helvetica", 11 if bold else 10)
        c.drawRightString(155 * mm, y, label)
        c.drawRightString(W - 20 * mm, y, money(val))
        y -= 7 * mm

    if any(l["gst_treatment"] == "gst_free" for l in lines):
        c.setFont("Helvetica-Oblique", 8)
        c.drawString(20 * mm, y, "* GST-free item")
        y -= 6 * mm

    c.setFont("Helvetica-Bold", 9)
    c.drawString(18 * mm, 40 * mm, "PAYMENT DETAILS")
    c.setFont("Helvetica", 9)
    c.drawString(18 * mm, 35 * mm, f"EFT: {spec['supplier']}  BSB 000-000  Acc 00000000 (sample only)")
    c.drawString(18 * mm, 30 * mm, f"Please use {spec['number']} as your payment reference.")
    c.setFont("Helvetica-Oblique", 7)
    c.setFillColor(colors.grey)
    c.drawString(18 * mm, 15 * mm, "Fictional sample invoice generated for software testing. Not a real business.")
    c.save()

    expected = {
        "supplier_name": spec["supplier"],
        "supplier_abn": fmt_abn(printed_abn),
        "supplier_email": spec["email"],
        "invoice_number": spec["number"],
        "invoice_date": spec["date"],
        "due_date": spec["due"],
        "is_tax_invoice": True,
        "amounts_include_gst": spec["inclusive"],
        "line_items": lines,
        "subtotal": subtotal,
        "gst_total": gst,
        "total": total,
        "currency": "AUD",
        "confidence": "high",
        "extraction_notes": "",
    }
    (OUT / f"{spec['file']}.expected.json").write_text(json.dumps(expected, indent=2))
    supplier = {"name": spec["supplier"], "abn": real_abn, "email": spec["email"]}
    return expected, supplier


if __name__ == "__main__":
    suppliers = []
    for spec in INVOICES:
        exp, sup = build(spec)
        suppliers.append(sup)
        print(f"{spec['file']}.pdf  ABN printed {exp['supplier_abn']}  total ${exp['total']:.2f}")
    (OUT / "suppliers.json").write_text(json.dumps(suppliers, indent=2))
    print("wrote samples/suppliers.json")
