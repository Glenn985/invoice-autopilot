"""FastAPI app: Xero connect, upload, review/approve UI.

Run:  uvicorn app.main:app --reload --port 8000
On Zoho Catalyst AppSail: python3 serve.py (see docs/deploy-catalyst.md)
"""
import threading
import time
from contextlib import asynccontextmanager
from html import escape

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response

from . import config, gmail, pipeline, security, store, xero_auth

# On a laptop the app stays up, so a timer checks Gmail. On Catalyst the app sleeps when nobody
# uses it, so Gmail is checked when the inbox is opened or when a scheduler calls /tasks/gmail-check.
GMAIL_TIMER = config.GMAIL_POLL_MINUTES > 0 and not config.ON_CATALYST


@asynccontextmanager
async def lifespan(_app):
    stop = threading.Event()
    if GMAIL_TIMER:
        threading.Thread(target=gmail.run_forever, args=(stop,), daemon=True).start()
    yield
    stop.set()


app = FastAPI(title="Invoice Autopilot", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

OPEN_PATHS = {"/healthz"}  # no password needed
TASK_PATHS = {"/tasks/gmail-check"}  # X-Task-Token instead of the password


@app.middleware("http")
async def guard(request: Request, call_next):
    store.catalyst_headers.set(dict(request.headers))  # lets Stratus storage act for this request
    path = request.url.path
    if path in OPEN_PATHS:
        return await call_next(request)
    if path in TASK_PATHS:
        if not security.task_token_ok(request.headers.get("x-task-token")):
            return PlainTextResponse("Missing or wrong X-Task-Token.", status_code=401)
        return await call_next(request)
    if security.password_required():
        if not config.APP_PASSWORD:
            return PlainTextResponse("This app is on the internet but has no APP_PASSWORD set, so it is locked. "
                                     "Set APP_PASSWORD in the hosting settings and restart.", status_code=503)
        if not security.credentials_ok(request.headers.get("authorization")):
            return PlainTextResponse("Sign in to use Invoice Autopilot.", status_code=401,
                                     headers={"WWW-Authenticate": 'Basic realm="Invoice Autopilot", charset="UTF-8"'})
    if request.method == "POST" and security.cross_site(request.headers):
        return PlainTextResponse("Refused: this form was sent from another website.", status_code=403)
    return await call_next(request)


@app.get("/healthz")
def healthz():
    return {"ok": True}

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
    modes = " · ".join(m for m, on in (("MOCK_XERO", config.MOCK_XERO), ("MOCK_LLM", config.MOCK_LLM)) if on)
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


# ------------------------------------------------------------------ gmail
def gmail_error(ex: Exception) -> HTMLResponse:
    return page("Gmail", f"<div class=card>{pill('error')} {escape(str(ex))}<p><a href='/'>Back</a></p></div>")


@app.get("/gmail/login")
def gmail_login():
    try:
        return RedirectResponse(gmail.authorize_url())
    except RuntimeError as ex:
        return gmail_error(ex)


@app.get("/gmail/callback")
def gmail_callback(code: str = "", state: str = "", error: str = ""):
    try:
        if error:
            raise RuntimeError(f"Google returned: {error}")
        gmail.handle_callback(code, state)
    except Exception as ex:  # noqa: BLE001
        return gmail_error(ex)
    return RedirectResponse("/")


@app.post("/gmail/check")
def gmail_check():
    store.spawn(gmail.check_now)  # in the background: reading several PDFs can pass Catalyst's 30 s limit
    return RedirectResponse("/", status_code=303)


@app.api_route("/tasks/gmail-check", methods=["GET", "POST"])
def task_gmail_check():
    """For a scheduler (e.g. a Catalyst cron), so emailed invoices arrive even when nobody opens the app."""
    started = gmail.check_if_due()
    return JSONResponse({"started": started}, status_code=202 if started else 200)


@app.post("/gmail/disconnect")
def gmail_disconnect():
    gmail.disconnect()
    return RedirectResponse("/", status_code=303)


def gmail_card() -> str:
    st = gmail.status()
    if not st["connected"]:
        return ("<div class=card><h2 style='margin-top:0'>Invoices from email</h2>"
                "<a class='btn pri' href='/gmail/login'>Connect Gmail</a>"
                "<p class=muted>Read-only. Invoices found in email still wait here for your approval.</p></div>")
    if config.GMAIL_POLL_MINUTES <= 0:
        every = "Checked only when you click"
    elif GMAIL_TIMER:
        every = f"Checked every {config.GMAIL_POLL_MINUTES} min"
    else:
        every = f"Checked when you open this page (at most every {config.GMAIL_POLL_MINUTES} min)"
    last = gmail.last_result()
    result = (f"<p>{pill('error') if last['error'] else ''} Last check {escape(last['at'])}: {escape(last['message'])}</p>"
              if last["at"] else "")
    if last.get("running_until", 0) > time.time():
        result += "<p class=muted>Checking email now. Refresh in a moment.</p>"
    again = " <a href='/gmail/login'>Reconnect Gmail</a>" if last["error"] else ""
    return f"""<div class=card><h2 style="margin-top:0">Invoices from email</h2>
<p>Connected to <b>{escape(st['email'] or '')}</b>. <span class=muted>{every}. Search: {escape(config.GMAIL_QUERY)}</span></p>{result}
<form method=post action="/gmail/check" style="display:inline"><button class="btn pri">Check email now</button></form>
<form method=post action="/gmail/disconnect" style="display:inline;margin-left:8px"><button class="btn no">Disconnect</button></form>{again}</div>"""


# ------------------------------------------------------------------ inbox
@app.get("/", response_class=HTMLResponse)
def inbox():
    if not GMAIL_TIMER:
        gmail.check_if_due()
    rows = ""
    for it in pipeline.list_items():
        e = it.get("extracted") or {}
        total = f"${e['total']:,.2f}" if e else ""
        rows += (f"<tr><td>{pill(it['status'])}</td><td><a href='/review/{it['id']}'>{escape(e.get('supplier_name', it['original_name']))}</a></td>"
                 f"<td>{escape(e.get('invoice_number', ''))}</td><td class=num>{total}</td><td class=muted>{escape(it['created_at'][:16].replace('T', ' '))}</td></tr>")
    rows = rows or "<tr><td colspan=5 class=muted>No invoices yet. Upload one above.</td></tr>"
    return page("Inbox", f"""{gmail_card()}
<div class=card><h2 style="margin-top:0">Drop in a supplier invoice</h2>
<form action="/upload" method="post" enctype="multipart/form-data">
<input type=file name=file accept="application/pdf" required> <button class="btn pri">Process invoice</button></form>
<p class=muted>AI reads the PDF, then ABN, GST, totals and duplicates are checked in plain Python before anyone can approve it.</p></div>
<div class=card><table><tr><th>Status</th><th>Supplier</th><th>Invoice</th><th class=num>Total</th><th>Received (UTC)</th></tr>{rows}</table></div>""")


@app.post("/upload")
async def upload(file: UploadFile = File(...)):
    data = await file.read()
    if not data.startswith(b"%PDF"):
        raise HTTPException(400, "Please upload a PDF.")
    item = pipeline.receive(data, file.filename or "invoice.pdf")
    store.spawn(pipeline.process, item["id"])  # the AI read can take longer than Catalyst's 30 s request limit
    return RedirectResponse(f"/review/{item['id']}", status_code=303)


@app.get("/pdf/{item_id}")
def pdf(item_id: str):
    data = pipeline.pdf_bytes(item_id)
    if data is None:
        raise HTTPException(404)
    return Response(data, media_type="application/pdf")


@app.get("/review/{item_id}", response_class=HTMLResponse)
def review(item_id: str):
    try:
        it = pipeline.load(item_id)
    except FileNotFoundError:
        raise HTTPException(404)
    if it["status"] == "error":
        return page("Error", f"<div class=card>{pill('error')} {escape(it.get('error', ''))}</div>")
    if it["status"] == "processing":
        return page("Processing", f"<meta http-equiv=refresh content=3><div class=card>{pill('processing')} "
                    "Reading this invoice. This page refreshes by itself.</div>")
    e = it["extracted"]
    src = it.get("source") or {}
    came_from = (f"<p class=muted>Emailed by <b>{escape(src['from'])}</b><br>Subject: {escape(src['subject'])}</p>"
                 if src.get("type") == "email" else "")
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
{came_from}<p>{contact_txt}</p>{actions}</div>
<div class=card><h3 style="margin-top:0">Checks</h3><table>{checks}</table></div>
<div class=card><h3 style="margin-top:0">Lines ({'GST-inclusive' if e['amounts_include_gst'] else 'GST-exclusive'})</h3>
<table><tr><th>Description</th><th class=num>Qty</th><th class=num>Unit</th><th class=num>Amount</th></tr>{lines}</table>
<table style="margin-top:10px;width:50%;margin-left:auto">{total_line}</table></div>
</div><div><p style="margin-top:0"><a href="/pdf/{item_id}" target=_blank>Open the PDF in a new tab ↗</a></p>
<iframe src="/pdf/{item_id}"></iframe></div></div>""")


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
