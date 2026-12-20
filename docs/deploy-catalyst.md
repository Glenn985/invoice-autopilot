# Deploy to Zoho Catalyst

The app runs on **Catalyst AppSail** (hosting for web apps) and keeps its data in a **Stratus bucket** (Catalyst's file storage). You get an HTTPS address like `https://invoice-autopilot-123456789.development.catalystappsail.com`.

## Why the app is built the way it is

AppSail behaves differently from a laptop, and the code allows for each difference:

| On AppSail | So the app… |
|---|---|
| The app is stopped after about 5 minutes without visitors, and its local disk goes with it | keeps tokens, the inbox, PDFs and the duplicate ledger in Stratus (`STORAGE=stratus`) |
| Up to 5 copies of the app can run at once | signs the Xero/Gmail sign-in state instead of remembering it in memory, and handles two copies refreshing the Xero token at the same moment |
| A request must finish within 30 seconds | reads invoices with the AI in the background; the review page refreshes itself until it's done |
| Nothing runs while the app is stopped | checks Gmail when you open the inbox, or when a scheduler calls `/tasks/gmail-check` |
| Anyone on the internet can reach it | asks for a password on every page, and refuses to serve at all if `APP_PASSWORD` isn't set |

## 1. One-time setup on your computer

1. Make a free account at **catalyst.zoho.com** and create a project (e.g. `invoice-autopilot`). Pick the **Australia** data centre if you're offered a choice.
2. Install Node.js (from nodejs.org), then the Catalyst command-line tool and sign in:
   ```bash
   npm install -g zcatalyst-cli
   catalyst login
   ```

## 2. Create the storage bucket

In the Catalyst console: **Cloud Scale → Stratus → Create bucket**. Name it, for example `invoice-autopilot-data`. Leave it **private** (no public access). This holds your Xero and Gmail tokens and your suppliers' invoices.

## 3. Settings: `.env.catalyst`

The hosted app's settings and secrets live in a file called `.env.catalyst` in the project folder. Like `.env`, it is git-ignored and never committed. It holds the same keys as `.env` (Xero, OpenAI, Gmail, …), plus:

| Variable | Value |
|---|---|
| `APP_PASSWORD` | the password for signing in (username `admin`, or set `APP_USERNAME`) |
| `APP_SECRET` | a long random value: `python3 -c "import secrets; print(secrets.token_urlsafe(32))"` |
| `STORAGE` / `STRATUS_BUCKET` | `stratus` / the bucket name from step 2 |
| `PUBLIC_BASE_URL` | the app's address |
| `XERO_REDIRECT_URI` / `GMAIL_REDIRECT_URI` | the app's address + `/callback` / + `/gmail/callback` |
| `MOCK_XERO` / `MOCK_LLM` | `0` |

**Change settings here, not in the Catalyst console.** Catalyst replaces the app's settings with this file on every deploy, so anything typed into the console is lost at the next deploy.

## 4. Build

```bash
source .venv/bin/activate
./scripts/build_catalyst.sh
```

This creates `build/appsail/`:

- `bundle/` is what gets uploaded: the app, `serve.py`, and every Python package, built for Catalyst's Linux servers.
- `app-config.json` sits next to it: the start command, plus the settings from `.env.catalyst`.

Your `.env` and `data/` folder are never copied.

## 5. Link and deploy

Once only: link this folder to your Catalyst project, and register the app. Find the IDs in the console URL, or ask Claude with the Catalyst plugin.

```bash
catalyst init --org <org id> -p <project id> -ni
catalyst appsail:add --name invoiceautopilot --stack python_3_13 --source "$PWD/build/appsail" \
  --build ./bundle --command "python3 serve.py" --overwrite-config
./scripts/build_catalyst.sh   # appsail:add overwrites app-config.json, so build again
```

Every deploy:

```bash
./scripts/build_catalyst.sh
catalyst deploy --only appsail:invoiceautopilot -ni
```

It prints the app's address, e.g. `https://invoiceautopilot-1234567890.development.catalystappsail.com`. Without `APP_PASSWORD`, the app shows *"no APP_PASSWORD set, so it is locked"*.

## 6. Tell Xero and Google about the new address

- **developer.xero.com → My Apps → your app → Configuration**: add the redirect URI `https://<your app address>/callback`. Keep the localhost one if you still run it on your laptop.
- **Google Cloud console → Clients → your client** (only if you use Gmail): add `https://<your app address>/gmail/callback`.

Open the app, sign in, and click **Connect Xero**. Then connect Gmail if you use it.

## 7. Optional: check Gmail on a schedule

Without this, emailed invoices are fetched whenever you open the inbox (at most every `GMAIL_POLL_MINUTES`). To have them waiting, and Slack notified, before you open it:

1. Add `TASK_TOKEN` (another long random value) to `.env.catalyst`, then rebuild and deploy.
2. In the console, create a **Cron** that calls a URL: `POST https://<your app address>/tasks/gmail-check` with the header `X-Task-Token: <your TASK_TOKEN>`. Catalyst's URL crons run at most hourly.

## Notes from the first deploy

- ~~Stratus access~~: confirmed working (20 Dec 2026). An uploaded invoice was saved, read in the background and checked.
- **PDF preview.** Catalyst sends `X-Frame-Options: DENY`, so the PDF beside the review may not show. Use the *Open the PDF in a new tab* link above it.
- **The first visit after a quiet spell.** It takes a few seconds while Catalyst starts the app again.
