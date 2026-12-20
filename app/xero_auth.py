"""Xero OAuth 2.0 (authorization code) with automatic, rotation-safe token refresh.

- Access tokens live 30 minutes; we refresh 2 minutes early.
- Xero ROTATES refresh tokens: every refresh returns a new one and the old one
  dies, so we persist the new token immediately.
- Tokens are kept in app/store.py, so every copy of the app (Catalyst may run several) shares them.
"""
import threading
import time
from urllib.parse import urlencode

import httpx

from . import config, security, store

AUTHORIZE_URL = "https://login.xero.com/identity/connect/authorize"
TOKEN_URL = "https://identity.xero.com/connect/token"
CONNECTIONS_URL = "https://api.xero.com/connections"

TOKENS_KEY = "tokens.json"
_lock = threading.Lock()


class NotConnected(Exception):
    pass


def _load() -> dict:
    return store.get_json(TOKENS_KEY)


def _save(data: dict) -> None:
    store.put_json(TOKENS_KEY, data)


def authorize_url() -> str:
    if not config.XERO_CLIENT_ID:
        raise RuntimeError("XERO_CLIENT_ID missing from .env")
    state = security.new_state("xero")
    return AUTHORIZE_URL + "?" + urlencode({
        "response_type": "code",
        "client_id": config.XERO_CLIENT_ID,
        "redirect_uri": config.XERO_REDIRECT_URI,
        "scope": config.XERO_SCOPES,
        "state": state,
    })


def _token_request(form: dict) -> dict:
    r = httpx.post(
        TOKEN_URL,
        data=form,
        auth=(config.XERO_CLIENT_ID, config.XERO_CLIENT_SECRET),
        timeout=30,
    )
    if r.status_code != 200:
        raise RuntimeError(f"Xero token endpoint {r.status_code}: {r.text}")
    tok = r.json()
    tok["expires_at"] = time.time() + int(tok.get("expires_in", 1800))
    return tok


def handle_callback(code: str, state: str) -> dict:
    if not security.check_state(state, "xero"):
        raise RuntimeError("Invalid or expired OAuth state. Start again from /login.")
    tok = _token_request({
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": config.XERO_REDIRECT_URI,
    })
    conns = httpx.get(
        CONNECTIONS_URL,
        headers={"Authorization": f"Bearer {tok['access_token']}"},
        timeout=30,
    ).json()
    tenant = _pick_tenant(conns)
    data = {**tok, "tenant_id": tenant["tenantId"], "tenant_name": tenant["tenantName"]}
    with _lock:
        _save(data)
    return data


def _pick_tenant(conns: list[dict]) -> dict:
    if not conns:
        raise RuntimeError("No Xero organisations were authorised. Tick the Demo Company on the consent screen.")
    if config.XERO_TENANT_ID:
        for c in conns:
            if c["tenantId"] == config.XERO_TENANT_ID:
                return c
    for c in conns:
        if "demo company" in (c.get("tenantName") or "").lower():
            return c
    return conns[0]


def get_session() -> tuple[str, str]:
    """Return (access_token, tenant_id), refreshing if needed."""
    with _lock:
        data = _load()
        if not data.get("refresh_token"):
            raise NotConnected("Not connected to Xero. Visit /login.")
        if time.time() > data["expires_at"] - 120:
            try:
                tok = _token_request({
                    "grant_type": "refresh_token",
                    "refresh_token": data["refresh_token"],
                })
            except RuntimeError:
                # Another copy of the app may have refreshed first, which kills our old refresh
                # token. If the stored tokens changed meanwhile, use theirs.
                latest = _load()
                if latest.get("refresh_token") and latest["refresh_token"] != data["refresh_token"]:
                    return latest["access_token"], latest["tenant_id"]
                raise
            data.update(tok)  # includes the NEW refresh_token
            _save(data)
        return data["access_token"], data["tenant_id"]


def status() -> dict:
    data = _load()
    if not data.get("refresh_token"):
        return {"connected": False}
    return {
        "connected": True,
        "tenant_name": data.get("tenant_name"),
        "access_token_expires_in_s": int(data["expires_at"] - time.time()),
    }


def disconnect() -> None:
    with _lock:
        store.get().delete(TOKENS_KEY)
