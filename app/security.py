"""Login and OAuth state, built to work when several copies of the app run at once.

Neither keeps anything in memory between requests: the password is checked on every
request (HTTP Basic), and the OAuth state is signed, so any copy of the app can verify it.
"""
import base64
import hashlib
import hmac
import secrets
import time

from . import config

_fallback_secret = secrets.token_bytes(32)  # fine on one laptop process; set APP_SECRET when hosted


def _secret() -> bytes:
    return config.APP_SECRET.encode() if config.APP_SECRET else _fallback_secret


# ---------------------------------------------------------------- OAuth state
def new_state(purpose: str) -> str:
    """A value that proves the OAuth callback answers a sign-in this app started, in the last 10 minutes."""
    body = f"{purpose}.{int(time.time())}.{secrets.token_urlsafe(12)}"
    return body + "." + _sign(body)


def check_state(state: str, purpose: str, max_age: int = 600) -> bool:
    try:
        p, ts, nonce, sig = state.split(".")
    except ValueError:
        return False
    body = f"{p}.{ts}.{nonce}"
    return (hmac.compare_digest(sig, _sign(body)) and p == purpose
            and ts.isdigit() and 0 <= time.time() - int(ts) <= max_age)


def _sign(body: str) -> str:
    return hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()[:32]


# ---------------------------------------------------------------- login
def password_required() -> bool:
    return bool(config.APP_PASSWORD) or config.ON_CATALYST


def credentials_ok(authorization: str | None) -> bool:
    if not config.APP_PASSWORD:
        return False
    if not authorization or not authorization.lower().startswith("basic "):
        return False
    try:
        user, _, pw = base64.b64decode(authorization[6:]).decode().partition(":")
    except Exception:  # noqa: BLE001 - malformed header
        return False
    # compare both, always, so timing says nothing about which part was wrong
    ok_user = hmac.compare_digest(user.encode(), config.APP_USERNAME.encode())
    ok_pw = hmac.compare_digest(pw.encode(), config.APP_PASSWORD.encode())
    return ok_user and ok_pw


def task_token_ok(token: str | None) -> bool:
    return bool(config.TASK_TOKEN) and bool(token) and hmac.compare_digest(token, config.TASK_TOKEN)


def cross_site(headers) -> bool:
    """Browsers resend a saved password to this site even when another site submits the form.
    Refuse form posts that a browser says came from somewhere else."""
    if headers.get("sec-fetch-site") == "cross-site":
        return True
    origin = headers.get("origin")
    if origin and origin != "null":
        # Behind a hosting proxy (Catalyst) the Host header is an internal name, so also accept
        # the app's public address.
        ours = {headers.get("x-forwarded-host"), headers.get("host"),
                config.PUBLIC_BASE_URL.split("://", 1)[-1].rstrip("/")}
        return origin.split("://", 1)[-1] not in ours
    return False
