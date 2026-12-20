"""Gmail intake: read-only OAuth, then feed PDF attachments into the normal pipeline.

- Scope is gmail.readonly: this app cannot send, delete or label email.
- Only messages matching GMAIL_QUERY are opened (default: the "Invoices" label).
- Nothing here approves anything. Emailed invoices wait on the review screen.
"""
import base64
import threading
import time
from urllib.parse import urlencode

import httpx

from . import config, pipeline, security, store

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
SCOPE = "https://www.googleapis.com/auth/gmail.readonly"

TOKENS_KEY = "gmail_tokens.json"
SEEN_KEY = "gmail_seen.json"
LAST_KEY = "gmail_last.json"  # outcome of the last check, shared by every copy of the app
CHECK_LEASE_S = 600  # a check claims the job for this long, so two copies don't check at once

_token_lock = threading.Lock()
_poll_lock = threading.Lock()  # the timer and the "Check email now" button must not overlap


# ---------------------------------------------------------------- storage
def _read(key: str) -> dict:
    return store.get_json(key)


def _write(key: str, data: dict) -> None:
    store.put_json(key, data)


# ---------------------------------------------------------------- OAuth
def configured() -> bool:
    return bool(config.GMAIL_CLIENT_ID and config.GMAIL_CLIENT_SECRET)


def status() -> dict:
    data = _read(TOKENS_KEY)
    return {"connected": bool(data.get("refresh_token")), "email": data.get("email")}


def authorize_url() -> str:
    if not configured():
        raise RuntimeError("GMAIL_CLIENT_ID and GMAIL_CLIENT_SECRET are missing from .env (see README).")
    state = security.new_state("gmail")
    return AUTHORIZE_URL + "?" + urlencode({
        "response_type": "code",
        "client_id": config.GMAIL_CLIENT_ID,
        "redirect_uri": config.GMAIL_REDIRECT_URI,
        "scope": SCOPE,
        "access_type": "offline",  # gives us a refresh token
        "prompt": "consent",
        "state": state,
    })


def _token_request(form: dict) -> dict:
    r = httpx.post(TOKEN_URL, timeout=30, data={
        **form, "client_id": config.GMAIL_CLIENT_ID, "client_secret": config.GMAIL_CLIENT_SECRET})
    if r.status_code != 200:
        if "invalid_grant" in r.text:
            raise RuntimeError("Google sign-in has expired or was revoked. Connect Gmail again.")
        raise RuntimeError(f"Google token endpoint {r.status_code}: {r.text[:300]}")
    tok = r.json()
    tok["expires_at"] = time.time() + int(tok.get("expires_in", 3600))
    return tok


def handle_callback(code: str, state: str) -> None:
    if not security.check_state(state, "gmail"):
        raise RuntimeError("Invalid or expired sign-in. Start again from Connect Gmail.")
    tok = _token_request({"grant_type": "authorization_code", "code": code,
                          "redirect_uri": config.GMAIL_REDIRECT_URI})
    if SCOPE not in tok.get("scope", "").split():
        raise RuntimeError("Gmail read permission was not ticked on Google's screen. Connect again and tick it.")
    r = httpx.get(API + "/profile", headers={"Authorization": f"Bearer {tok['access_token']}"}, timeout=30)
    if r.status_code != 200:
        raise RuntimeError(f"Gmail API {r.status_code}: {r.text[:300]}")
    with _token_lock:
        _write(TOKENS_KEY, {**tok, "email": r.json()["emailAddress"]})


def disconnect() -> None:
    with _token_lock:
        data = _read(TOKENS_KEY)
        store.get().delete(TOKENS_KEY)
    if data.get("refresh_token"):
        try:
            httpx.post(REVOKE_URL, data={"token": data["refresh_token"]}, timeout=10)
        except httpx.HTTPError:
            pass  # local copy is gone either way


def _access_token() -> str:
    with _token_lock:
        data = _read(TOKENS_KEY)
        if not data.get("refresh_token"):
            raise RuntimeError("Gmail is not connected.")
        if time.time() > data["expires_at"] - 120:
            data.update(_token_request({"grant_type": "refresh_token", "refresh_token": data["refresh_token"]}))
            _write(TOKENS_KEY, data)
        return data["access_token"]


def _get(path: str, **params) -> dict:
    r = httpx.get(API + path, params=params, timeout=60, headers={"Authorization": f"Bearer {_access_token()}"})
    if r.status_code != 200:
        raise RuntimeError(f"Gmail API {r.status_code}: {r.text[:300]}")
    return r.json()


# ---------------------------------------------------------------- reading mail
def _message_ids() -> list[str]:
    ids, page = [], None
    while True:
        params = {"q": config.GMAIL_QUERY, "maxResults": 100, **({"pageToken": page} if page else {})}
        data = _get("/messages", **params)
        ids += [m["id"] for m in data.get("messages", [])]
        page = data.get("nextPageToken")
        if not page:
            return ids[::-1]  # Gmail lists newest first; process oldest first


def _pdf_parts(part: dict):
    """Attachments can be nested, e.g. inside a forwarded email."""
    name = part.get("filename") or ""
    if name and (part.get("mimeType") == "application/pdf" or name.lower().endswith(".pdf")):
        yield part
    for child in part.get("parts") or []:
        yield from _pdf_parts(child)


def _download(message_id: str, part: dict) -> bytes:
    body = part.get("body", {})
    data = body.get("data")
    if data is None:
        data = _get(f"/messages/{message_id}/attachments/{body['attachmentId']}")["data"]
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def poll() -> int:
    """Ingest PDFs from matching emails not seen before. Returns how many were added."""
    with _poll_lock:
        if not pipeline._xero_ready():
            # Otherwise the Xero duplicate and supplier ABN checks would be skipped.
            raise RuntimeError("Xero is not connected, so emailed invoices are waiting. Connect Xero first.")
        seen = _read(SEEN_KEY)
        added = 0
        for mid in _message_ids():
            if mid in seen:
                continue
            msg = _get(f"/messages/{mid}", format="full")
            headers = {h["name"].lower(): h["value"] for h in msg["payload"].get("headers", [])}
            for part in _pdf_parts(msg["payload"]):
                key = f"{mid}:{part.get('partId', '')}"  # attachmentId changes between calls, partId doesn't
                if key in seen:
                    continue
                pdf = _download(mid, part)
                if pdf.startswith(b"%PDF"):
                    pipeline.ingest(pdf, part["filename"], source={
                        "type": "email", "from": headers.get("from", ""), "subject": headers.get("subject", "")})
                    added += 1
                seen[key] = int(time.time())
                _write(SEEN_KEY, seen)  # save as we go, so a crash can't re-import
            seen[mid] = int(time.time())
            _write(SEEN_KEY, seen)
        return added


def last_result() -> dict:
    return {"at": None, "message": "", "error": False, **_read(LAST_KEY)}


def check_now() -> None:
    """poll(), with the outcome kept for the inbox page instead of raised."""
    _write(LAST_KEY, {**last_result(), "running_until": time.time() + CHECK_LEASE_S})
    try:
        n = poll()
        msg, err = f"{n} new invoice{'' if n == 1 else 's'}", False
    except Exception as e:  # noqa: BLE001 - shown in the UI; the timer must survive
        msg, err = str(e), True
    _write(LAST_KEY, {"at": time.strftime("%H:%M UTC", time.gmtime()), "checked_at": time.time(),
                      "message": msg, "error": err, "running_until": 0})


def due() -> bool:
    """Connected, not being checked right now, and the last check is older than GMAIL_POLL_MINUTES."""
    if config.GMAIL_POLL_MINUTES <= 0 or not status()["connected"]:
        return False
    last = last_result()
    now = time.time()
    return now > last.get("running_until", 0) and now - last.get("checked_at", 0) >= config.GMAIL_POLL_MINUTES * 60


def check_if_due() -> bool:
    """Start a background check if one is due. Returns True if it started one."""
    if not due():
        return False
    _write(LAST_KEY, {**last_result(), "running_until": time.time() + CHECK_LEASE_S})  # claim it first
    store.spawn(check_now)
    return True


def run_forever(stop: threading.Event) -> None:
    """On a laptop: check every GMAIL_POLL_MINUTES. (On Catalyst the app sleeps when idle, so it
    checks when the inbox is opened, or when a scheduler calls /tasks/gmail-check.)"""
    while not stop.is_set():
        if status()["connected"]:
            check_now()
        stop.wait(config.GMAIL_POLL_MINUTES * 60)
