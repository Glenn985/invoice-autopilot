# Invoice Autopilot (Xero, Australia)

![tests](https://github.com/Glenn985/invoice-autopilot/actions/workflows/tests.yml/badge.svg)

**Supplier invoice PDF → AI reads it → plain-Python checks (ABN, GST, totals, duplicates) → a human approves → Draft Bill in Xero with the PDF attached.**

Built as a weekend project to learn Xero's API, OAuth 2.0 and safe AI data extraction for Australian bookkeeping.

![Draft bill created in Xero by the app, with the supplier PDF attached](docs/xero-draft-bill.png)

## How it works

```
 PDF ──► AI extraction ──► Validation (code, not AI) ──► Review screen ──► Xero API
         (strict schema)     ABN checksum                 Approve / Reject   draft bill
                             GST = 10% (incl/excl,                           + PDF attachment
                             GST-free lines)
                             lines = subtotal = total
                             duplicates (local + Xero)
```

The AI only **reads**. Every number it returns is re-checked in plain Python, and any failed check blocks approval. Nothing is written to Xero until a person clicks **Approve**, and bills are always created as **drafts**.

| Sample | What it tests | Result |
|---|---|---|
| `1_sparky_clean.pdf` | Normal GST-exclusive invoice | ✅ Passes → draft bill in Xero |
| `2_coastal_mixed_gst.pdf` | GST-inclusive, with one GST-free line | ✅ Passes, GST-free line → `EXEMPTEXPENSES` |
| `3_metro_bad_abn.pdf` | ABN typo on the invoice | ⛔ Blocked: fails ATO checksum and doesn't match Xero |
| `1_sparky_clean.pdf` again | Resent invoice | ⛔ Blocked as a duplicate |

## Project layout

```
app/
  xero_auth.py    OAuth 2.0 with rotation-safe automatic token refresh
  xero_client.py  Xero API: contacts, duplicate lookup, draft bill, attachment (+ MockXero)
  schema.py       Pydantic schema the AI fills via structured outputs
  extract.py      PDF -> ExtractedInvoice (OpenAI by default, Claude optional)
  validate.py     ABN checksum, GST maths, totals, dates, duplicates
  pipeline.py     ingest / approve / reject, optional Slack notification
  main.py         FastAPI web app: connect Xero, inbox, review + approve
make_samples.py   generates the 3 fictional sample invoices + answer keys
seed.py           creates the sample suppliers in Xero via the API
process.py        command-line: run PDFs through extraction + checks
tests/            12 tests, including a full offline end-to-end run
```

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```

### Try it offline (no keys needed)

```bash
pytest -q                                            # 12 passed
MOCK_XERO=1 MOCK_LLM=1 python seed.py
MOCK_XERO=1 MOCK_LLM=1 uvicorn app.main:app --port 8000
```
Open http://localhost:8000 and upload the PDFs from `samples/`.

### Run it against Xero

1. Create an app at **developer.xero.com → My Apps → New app**: *Multiple organisations → Web app (standard OAuth 2.0)*.
   Company URL `https://localhost:8000`, redirect URI `http://localhost:8000/callback`. Generate a client secret.
2. Fill in `.env`: `XERO_CLIENT_ID`, `XERO_CLIENT_SECRET`, `OPENAI_API_KEY`.
   Optionally set `XERO_TENANT_ID` to lock the app to one organisation.
3. `uvicorn app.main:app --port 8000`, open http://localhost:8000 → **Connect Xero**, then pick a **test** organisation (e.g. Demo Company).
4. `python seed.py`, then upload the samples.

Draft bills appear in Xero under **Purchases → Bills to pay → Draft**.

## Design notes

- **Scopes:** Xero apps created on or after 2 March 2026 must use granular scopes, so the app requests `accounting.invoices`, `accounting.contacts`, `accounting.attachments`, `accounting.settings.read` and `offline_access`.
- **Tokens:** access tokens last 30 minutes. Xero rotates the refresh token on every refresh, so the new one is saved atomically before it's used (`data/tokens.json`, file mode 600, git-ignored).
- **Money maths** uses `Decimal`, never floats. GST tolerance allows a cent of rounding per line.
- **Duplicates** are caught three ways: the same PDF file (SHA-256), the same supplier + invoice number in the app's records, and an existing bill in Xero. The Xero check runs on upload and again just before the bill is created.
- **Rate limits:** HTTP 429 responses are retried, honouring `Retry-After`.
- **Xero's rules:** Xero data is never used to train AI models (only the supplier PDF is sent to the model), and Xero's web interface is never automated. Everything goes through the API.

## What I learned

Full write-up, including the incident where an AI agent got my browser blocked by Xero: **[Security: what I learned](docs/SECURITY_LEARNINGS.md)**

- How OAuth 2.0 actually works: authorisation codes, client secrets, redirect URIs, and refresh-token rotation.
- Getting reliable structured data out of an AI model with a strict schema, and why the model should never be the final check.
- Writing deterministic guardrails for financial data (ABN checksum, GST maths, duplicate detection).
- Working with a real accounting API: contacts, bills, tax types, attachments, and its limits (e.g. Xero doesn't allow bank reconciliation through the API).

## Not built yet

- Splitting lines across expense accounts and job/tracking categories
- Supplier price-change alerts
- Safe retries for timeouts (idempotency keys) and partial failures (bill created, attachment failed)
- Approve/Reject buttons inside Slack (currently a link to the review page)

## Licence

MIT. See [LICENSE](LICENSE). Sample invoices, businesses and ABNs are fictional.
