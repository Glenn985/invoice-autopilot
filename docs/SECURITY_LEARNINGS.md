# Security: what I learned building Invoice Autopilot

This project connects an AI model and my own code to a real accounting system (Xero). Most of what I learned along the way was about security: how apps prove who they are, what to keep secret, and what happens when an AI agent touches a website it shouldn't. These are my notes.

---

## 1. OAuth vs app passwords

**App passwords** (like the ones Gmail lets you create for older email apps):
- One long-lived secret. It never expires and usually has full account access.
- Works until you delete it, so if it leaks, the attacker has access until you notice.

**OAuth** (what this project uses for Xero):
- The app **never sees my Xero password**. I log in on Xero's own page and approve specific permissions.
- **Scopes = least privilege.** The app only asks for invoices, contacts, attachments and read-only settings. No payroll, no bank data.
- Xero gives the app **two tokens**:

| | Access token | Refresh token |
|---|---|---|
| Used for | Every API call | Getting a new access token |
| Sent to | Xero's API, on every request | Only Xero's login server |
| Lasts | 30 minutes | 60 days, **single use** |
| Stolen alone, it lets an attacker… | Use Xero for up to 30 minutes | Nothing: refreshing also needs the app's **client secret** |

The analogy that made it click for me is a gym:
- The **access token** is today's wristband. You show it at every door, so it expires fast.
- The **refresh token** is your membership card. It only goes to the front desk, which also checks your ID (the client secret), and the desk swaps it for a new card every time.

Why the short-lived token isn't pointless:
- The token that's exposed most often (sent on every request, likely to end up in logs) is the one that dies fastest.
- Every refresh is a check-in. If I **disconnect the app in Xero**, the next refresh is refused and access stops within 30 minutes.
- Refresh tokens rotate, so an old stolen one is already dead, and two parties using the same one gets noticed.

How it works in this code (`app/xero_auth.py`):
- Tokens are stored in `data/tokens.json`. Before each Xero call, the app checks the expiry. If there are fewer than 2 minutes left, it refreshes, then **saves the new refresh token immediately**, because the old one stops working.
- It doesn't refresh on a timer. If the app sits idle for a few days, the first request afterwards refreshes once. After 60 days unused, I reconnect.

## 2. Secrets and where they live

- **Bearer tokens are like cash.** Whoever holds the token can use it. No password or 2FA is checked on each request.
- What's secret in this project:
  - `.env`: the Xero client ID and secret, and the OpenAI key
  - `data/tokens.json`: the live Xero tokens
- Both are in `.gitignore` and **never committed**, not even to a private repo:
  - Bots scan GitHub for leaked keys within minutes.
  - Private repos get shared or made public by accident.
  - Git history keeps deleted files.
- The token file is saved with permission `600` (only my Mac user can read it) and written atomically (temp file, then swap), so a crash can't corrupt it.
- It's still **plain text**. A real product should keep tokens in an encrypted database, a secrets manager, or the OS keychain.
- **If something leaks:**
  - Disconnect the app in Xero (Settings → Connected apps), which kills the tokens.
  - Regenerate the client secret on developer.xero.com.
  - Rotate the OpenAI key.
- Check nothing secret is tracked: `git ls-files | grep -E "tokens|\.env$|^data/"` should print nothing.

## 3. How AI connectors work (MCP)

- A **connector** is an MCP server: a set of tools an AI can call ("get bills", "get contacts") that talk to a service's **API**. It never clicks the website.
- I connected **Xero's official Claude connector**. It's **read-only by design**: Claude can look up bills, contacts and reports, but can't create, edit, approve or pay anything.
- The **Xero MCP server** (a developer tool) can write, but its unattended, no-sign-in mode ("client credentials") needs a **paid** Xero developer plan. The free plan only allows app types where a person signs in.
- The connector showed me something I'd missed: my app and Claude were looking at **two different Xero organisations**. My "test" bill had gone into an organisation literally named **"None"**, not the Demo Company. Lesson: confirm which organisation you're writing to, and keep test data in test organisations.

## 4. Incident: an AI agent got my browser blocked by Xero

**What happened:** I let Claude control my Chrome (through the Claude in Chrome extension) to set up my Xero developer app and look at Xero pages for me. The next day, **go.xero.com returned a blank `403 Forbidden`** in my normal Chrome, but **worked fine in incognito**.

**Diagnosis:**
- The 403 came from **Akamai**, Xero's bot protection (an `akamai-grn` response header). It wasn't my code, my account or Xero's app itself.
- My normal Chrome had Akamai's bot-detection cookies (`_abck`, `bm_sz`). Incognito starts with no cookies and no extensions.
- Automated browsing leaves fingerprints: page loads without real mouse movement, precise timing, an automation connection on the tab. Bot protection can't tell "AI helping me" from "bot scraping financial data".
- Clearing the bot cookies from the page wasn't enough. Some can only be removed in Chrome's own settings, and flags can last hours to a day.

**The fix:**
- Stopped all AI browser automation on Xero's website.
- Cleared xero.com site data in Chrome's settings and used incognito in the meantime.
- Moved everything Xero-related to proper channels: **my app through the Xero API**, and **Xero's read-only connector** when I want Claude to check something.

**Why it mattered beyond the block:** when I created the Xero app, I agreed that it *"doesn't use bots, screen scraping, or robotic process automation inside Xero"*. Browser automation inside Xero breaks that, and with real clients it could put their accounts at risk.

**Lessons:**
- **Websites are for humans; APIs are for software.** If an API exists, use it.
- "Just reading a page" with an AI agent still counts as automated traffic.
- Screenshots or copy-paste are a zero-risk way to show an AI what's on screen.
- If a site works in incognito but not in your normal browser, suspect **cookies or extensions** first.

## 5. Designing for trust with AI

- **AI reads, code decides.** The model only extracts data into a strict schema. Plain Python checks:
  - the ABN checksum
  - GST maths (including GST-free lines)
  - totals
  - duplicates
  - that the ABN matches the one Xero already has for the supplier (catches swapped digits, a common invoice-fraud trick)
- **A human approves** before anything reaches Xero, and bills are always created as **drafts**.
- Duplicates are checked against both my own records and Xero, and again right before writing.
- Only the supplier's PDF goes to the AI model. **Xero data is never used to train AI models**, which I also agreed to when creating the Xero app.

## 6. How Claude helped

- **Scaffolded the project:** OAuth flow, Xero API client, validation rules, sample invoices, and 12 tests that run automatically on GitHub.
- **Explained concepts as I went:** tokens, scopes, refresh-token rotation, bearer tokens, MCP. I kept asking "why?" until it made sense.
- **Debugged real problems with me:**
  - Xero rejecting an `http://` Company URL
  - `python` vs `python3` and virtual environments on macOS
  - `.env` edits not saving
  - switching the AI provider from Claude to OpenAI to use my existing credits
  - the OpenAI API needing separate credits from ChatGPT
  - finding that my app was writing to the wrong Xero organisation
- **Kept secrets safe:** checked the repo for leaked keys before and after pushing, and wrote a push script that refuses to commit secret files.
- **Was upfront about limits and mistakes:** it couldn't run commands on my Mac or reach my Xero from its cloud workspace, it told me which features weren't built yet, and it owned up that its own browser automation caused the Xero block.
