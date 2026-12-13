# Invoice Autopilot (Xero AU)

Supplier PDF → Claude extracts → Python checks (ABN, GST, totals, duplicates) → human approves → **Draft Bill in Xero with the PDF attached**.

```
app/
  xero_auth.py    OAuth 2.0 + rotation-safe auto refresh (tokens in data/tokens.json, chmod 600)
  xero_client.py  contacts, duplicate lookup, draft bill, attachment (+ MockXero for offline)
  schema.py       Pydantic schema Claude fills via Structured Outputs
  extract.py      PDF -> ExtractedInvoice (claude messages.parse, output_format=Pydantic)
  validate.py     ABN checksum, GST 10% (incl/excl, GST-free lines), totals, dates, duplicates
  pipeline.py     ingest / approve / reject, Slack notification
  main.py         FastAPI: /login /callback, inbox, review + approve UI
make_samples.py   3 fictional AU tax invoices + answer keys
seed.py           create sample suppliers in Xero via the API
process.py        CLI: run PDFs through extraction + checks
tests/            12 tests incl. a full mock end-to-end run
```

## 1. Install

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```

## 2. Try it offline first (no keys needed, 2 minutes)

```bash
pytest -q                                   # 12 passed
MOCK_XERO=1 MOCK_CLAUDE=1 python seed.py
MOCK_XERO=1 MOCK_CLAUDE=1 uvicorn app.main:app --port 8000
```
Open http://localhost:8000, upload the PDFs in `samples/`. (Windows PowerShell: `$env:MOCK_XERO=1; $env:MOCK_CLAUDE=1; uvicorn ...`)
Before going live, delete `data/mock_xero.json`, `data/ledger.json` and `data/inbox/`.

## 3. Go live

1. **Xero app** (already created: *Invoice Autopilot Dev*). On its Configuration page, *Generate a secret*, then put the Client ID and secret into `.env`.
   Redirect URI must be exactly `http://localhost:8000/callback`.
2. **Demo Company**: in Xero, org switcher → *Try the Demo Company* (country: Australia).
3. **Claude**: add `ANTHROPIC_API_KEY` to `.env`.
4. Run `uvicorn app.main:app --port 8000`, open http://localhost:8000 → **Connect Xero** → tick *Demo Company (AU)* on the consent screen.
5. `python seed.py` creates Sparky + Metro as suppliers (Coastal is left out on purpose so the demo shows a new supplier being created).
6. Upload the 3 samples. Expected:
   | PDF | Result |
   |---|---|
   | 1_sparky_clean | ✅ pending → approve → Draft Bill + PDF in Xero |
   | 2_coastal_mixed_gst | ✅ GST-inclusive, GST-free water line → `EXEMPTEXPENSES`, new supplier created |
   | 3_metro_bad_abn | ⛔ blocked: ABN checksum fails *and* differs from the ABN on file in Xero |
   | 1_sparky_clean again | ⛔ blocked: duplicate (local ledger + Xero lookup) |

Bills land under **Business → Bills to pay → Draft**. Default expense account is `429` (General Expenses); change `XERO_DEFAULT_ACCOUNT_CODE` if needed.

## Slack

Set `SLACK_WEBHOOK_URL` (Slack → *Incoming Webhooks*) and each processed invoice posts a summary + **Review & approve** button linking to the review page.
For phone approvals, expose the app with `ngrok http 8000` and set `PUBLIC_BASE_URL` to the ngrok URL.
In-Slack Approve/Reject buttons need a Slack *app* with Interactivity (a webhook can't receive clicks). That's the next upgrade: add a `/slack/actions` endpoint that calls `pipeline.approve()`.

## Notes

- Scopes: new Xero apps (created on/after 2 Mar 2026) only accept granular scopes, so we request `accounting.invoices accounting.contacts accounting.attachments accounting.settings.read` + `offline_access`.
- Xero rotates refresh tokens on every refresh; the new one is written atomically before use. If you're ever locked out, delete `data/tokens.json` and reconnect.
- Free Starter tier: 5 connected orgs, 1,000 calls/day/org. Plenty for the build and first pilots.
- Xero data must not be used to train AI models (you agreed to this). Claude only reads the *supplier PDF* here, so that's fine. Don't automate Xero's web UI; everything goes through the API.
- `data/` holds tokens and invoices: it's git-ignored. Keep it that way.

## 90-second Loom script

1. (0–10s) "Tradies spend hours keying supplier bills into Xero. Watch this."
2. (10–30s) Drop `1_sparky_clean.pdf`: fields extracted, every check green, supplier matched.
3. (30–45s) Approve → open the bill in Xero → show the PDF attached.
4. (45–65s) Drop `3_metro_bad_abn.pdf` → blocked: ABN typo + doesn't match Xero. "This is how invoice fraud gets caught."
5. (65–80s) Re-send Sparky → blocked as duplicate. "No double payments."
6. (80–90s) "Every bill still gets a human yes. Setup takes a day. Want it for your business?"
