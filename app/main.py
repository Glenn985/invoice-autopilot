"""FastAPI app: Xero connect, upload, review/approve UI.

Run:  uvicorn app.main:app --reload --port 8000
"""
from html import escape

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from . import config, pipeline, xero_auth

app = FastAPI(title="Invoice Autopilot")

CSS = """
*{box-sizing:border-box}body{font:15px/1.45 -apple-system,Segoe UI,Roboto,sans-serif;margin:0;background:#f4f6f9;color:#1c2430}
header{background:#13294b;color:#fff;padding:14px 28px;display:flex;justify-content:space-between;align-items:center}
header a{color:#cfe0ff;text-decoration:none;margin-left:16px}main{max-width:1200px;margin:24px auto;padding:0 20px}
.card{background:#fff;border-radius:10px;box-shadow:0 1px 3px #0001;padding:20px;margin-bottom:18px}
table{width:100%;border-collapse:collapse}td,th{padding:7px 8px;border-bottom:1px solid #eef0f3;text-align:left;vertical-align:top}
th{font-size:12px;text-transform:uppercase;color:#6b7686;letter-spacing:.04em}.num{text-align:right;font-variant-numeric:tabular-nums}
.pill{display:inline-block;padding:2px 9px;border-radius:99px;font-size:12px;font-weight:600}
.pass{background:#e3f6ea;color:#17703a}.warn{background:#fff4d6;color:#8a5a00}.fail{background:#fde4e4;color:#a11b1b}
.pending{background:#e6efff;color:#1f4fb3}.approved{background:#e3f6ea;color:#17703a}.blocked,.error{background:#fde4e4;color:#a11b1b}
.rejected{background:#eceef1;color:#59626e}.processing{background:#eceef1;color:#59626e}
.btn{border:0;border-radius:8px;padding:10px 18px;font-weight:600;cursor:pointer;font-size:15px;text-decoration:none;display:inline-block}
.go{background:#13a05b;color:#fff}.no{background:#e9ecf0;color:#333}.pri{background:#1f5fd6;color:#fff}.btn[disabled]{opacity:.4;cursor:not-allowed}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:18px}iframe{width:100%;height:820px;border:1px solid #dde2e8;border-radius:8px;background:#fff}
.muted{color:#6b7686}.big{font-size:26px;font-weight:700}a{color:#1f5fd6}
"""


def page(title: str, body: str) -> HTMLResponse:
    st = xero_auth.status() if not config.MOCK_XERO else {"connected": True, "tenant_name": "MOCK Xero"}
    conn = (f"Xero: <b>{escape(st.get('tenant_name') or '')}</b> <a href='/logout'>disconnect</a>"
            if st["connected"] else "<a href='/login'>Connect Xero →</a>")
    modes = " · ".join(m for m, on in (("MOCK_XERO", config.MOCK_XERO), ("MOCK_CLAUDE", config.MOCK_CLAUDE)) if on)
    return HTMLResponse(f"""<!doctype html><html><head><meta charset=utf-8><title>{escape(title)}</title>
<style>{CSS}</style></head><body><header><div><b>Invoice Autopilot</b> <span style="opacity:.6">{modes}</span>
<a href="/">Inbox</a></div><div>{conn}</div></header><main>{body}</main></body></html>""")


def pill(s: str) -> str:
    return f"<span class='pill {escape(s)}'>{escape(s)}</span>"


# ------------------------------------------------------------------ auth
@app.get("/login")
def login():
    return RedirectResponse(xero_auth.authorize_url())


@app.get("/callback")
def callback(code: str = "", state: str = "", error: str = ""):
    if error:
        raise HTTPException(400, f"Xero returned error: {error}")
    data = xero_auth.handle_callback(code, state)
    return RedirectResponse(f"/?connected={data['tenant_name']}")


@app.get("/logout")
def logout():
    xero_auth.disconnect()
    return RedirectResponse("/")


@app.get("/status")
def status():
    return xero_auth.status()


# ------------------------------------------------------------------ inbox
@app.get("/", response_class=HTMLResponse)
def inbox():
    rows = ""
    for it in pipeline.list_items():
        e = it.get("extracted") or {}
        total = f"${e['total']:,.2f}" if e else ""
        rows += (f"<tr><td>{pill(it['status'])}</td><td><a href='/review/{it['id']}'>{escape(e.get('supplier_name', it['original_name']))}</a></td>"
                 f"<td>{escape(e.get('invoice_number', ''))}</td><td class=num>{total}</td><td class=muted>{escape(it['created_at'][:16].replace('T', ' '))}</td></tr>")
    rows = rows or "<tr><td colspan=5 class=muted>No invoices yet. Upload one above.</td></tr>"
    return page("Inbox", f"""
<div class=card><h2 style="margin-top:0">Drop in a supplier invoice</h2>
<form action="/upload" method="post" enctype="multipart/form-data">
<input type=file name=file accept="application/pdf" required> <button class="btn pri">Process invoice</button></form>
<p class=muted>Claude reads the PDF, then ABN, GST, totals and duplicates are checked in plain Python before anyone can approve it.</p></div>
<div class=card><table><tr><th>Status</th><th>Supplier</th><th>Invoice</th><th class=num>Total</th><th>Received (UTC)</th></tr>{rows}</table></div>""")


@app.post("/upload")
async def upload(file: UploadFile = File(...)):
    data = await file.read()
    if not data.startswith(b"%PDF"):
        raise HTTPException(400, "Please upload a PDF.")
    item = pipeline.ingest(data, file.filename or "invoice.pdf")
    return RedirectResponse(f"/review/{item['id']}", status_code=303)


@app.get("/pdf/{item_id}")
def pdf(item_id: str):
    p = pipeline.pdf_path(item_id)
    if not p.exists() or not item_id.isalnum():
        raise HTTPException(404)
    return FileResponse(p, media_type="application/pdf")


@app.get("/review/{item_id}", response_class=HTMLResponse)
def review(item_id: str):
    try:
        it = pipeline.load(item_id)
    except FileNotFoundError:
        raise HTTPException(404)
    if it["status"] == "error":
        return page("Error", f"<div class=card>{pill('error')} {escape(it.get('error', ''))}</div>")
    e = it["extracted"]
    lines = "".join(
        f"<tr><td>{escape(l['description'])}{' <span class=\"pill warn\">GST-free</span>' if l['gst_treatment'] == 'gst_free' else ''}</td>"
        f"<td class=num>{l['quantity']:g}</td><td class=num>${l['unit_price']:,.2f}</td><td class=num>${l['line_total']:,.2f}</td></tr>"
        for l in e["line_items"])
    checks = "".join(f"<tr><td>{pill(c['status'])}</td><td><b>{escape(c['name'])}</b><br><span class=muted>{escape(c['detail'])}</span></td></tr>"
                     for c in it["checks"])
    contact = it.get("contact") or {}
    contact_txt = (f"Existing Xero contact: <b>{escape(contact['name'])}</b>" if contact.get("matched")
                   else "New supplier will be created in Xero on approval" if contact else "Xero not checked")

    if it["status"] == "pending":
        actions = f"""<form method=post action="/review/{item_id}/approve" style="display:inline"><button class="btn go">Approve → push to Xero</button></form>
<form method=post action="/review/{item_id}/reject" style="display:inline;margin-left:8px"><input name=reason placeholder="Reason (optional)">
<button class="btn no">Reject</button></form>"""
    elif it["status"] == "blocked":
        actions = "<button class='btn go' disabled>Approve</button> <span class=muted>Blocked: fix the failed checks (or ask the supplier for a corrected invoice).</span>" \
                  f"<form method=post action='/review/{item_id}/reject' style='display:inline;margin-left:8px'><button class='btn no'>Reject</button></form>"
    elif it["status"] == "approved":
        x = it["xero"]
        note = f"<p class='pill warn'>{escape(x['note'])}</p>" if x.get("note") else ""
        actions = (f"<p>{pill('approved')} by {escape(it['approved_by'])}. Draft bill created with the PDF attached.</p>"
                   f"<a class='btn pri' href='{escape(x['url'])}' target=_blank>Open bill in Xero ↗</a>{note}")
    else:
        actions = f"<p>{pill(it['status'])} {escape(it.get('reject_reason', ''))}</p>"

    total_line = (f"<tr><td>Total (inc GST)</td><td class=num><b>${e['total']:,.2f}</b></td></tr><tr><td class=muted>Includes GST</td><td class='num muted'>${e['gst_total']:,.2f}</td></tr>"
                  if e["amounts_include_gst"] else
                  f"<tr><td>Subtotal</td><td class=num>${e['subtotal']:,.2f}</td></tr><tr><td>GST</td><td class=num>${e['gst_total']:,.2f}</td></tr>"
                  f"<tr><td><b>Total</b></td><td class=num><b>${e['total']:,.2f}</b></td></tr>")
    return page(f"Review {e['invoice_number']}", f"""
<div class=grid><div>
<div class=card><div class=muted>{escape(e['supplier_name'])} · ABN {escape(e.get('supplier_abn') or 'none')}</div>
<div class=big>${e['total']:,.2f} <span class=muted style="font-size:15px;font-weight:400">inc GST · {escape(e['invoice_number'])} · {escape(e['invoice_date'])} → due {escape(e.get('due_date') or 'n/a')}</span></div>
<p>{contact_txt}</p>{actions}</div>
<div class=card><h3 style="margin-top:0">Checks</h3><table>{checks}</table></div>
<div class=card><h3 style="margin-top:0">Lines ({'GST-inclusive' if e['amounts_include_gst'] else 'GST-exclusive'})</h3>
<table><tr><th>Description</th><th class=num>Qty</th><th class=num>Unit</th><th class=num>Amount</th></tr>{lines}</table>
<table style="margin-top:10px;width:50%;margin-left:auto">{total_line}</table></div>
</div><div><iframe src="/pdf/{item_id}"></iframe></div></div>""")


@app.post("/review/{item_id}/approve")
def approve(item_id: str):
    try:
        pipeline.approve(item_id)
    except Exception as ex:  # noqa: BLE001
        return page("Approval failed", f"<div class=card>{pill('error')} {escape(str(ex))}<p><a href='/review/{item_id}'>Back</a></p></div>")
    return RedirectResponse(f"/review/{item_id}", status_code=303)


@app.post("/review/{item_id}/reject")
def reject(item_id: str, reason: str = Form("")):
    pipeline.reject(item_id, reason)
    return RedirectResponse(f"/review/{item_id}", status_code=303)
