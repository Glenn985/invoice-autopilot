"""What hosting on Zoho Catalyst depends on: login, OAuth state, background work, Stratus storage."""
import base64
import importlib
import sys
import time
import types

import pytest
from fastapi.testclient import TestClient

from .test_end_to_end import ROOT, env  # noqa: F401 - fixture


def basic(user, pw):
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()}


@pytest.fixture()
def web(env, monkeypatch):  # noqa: F811
    pipeline, xc = env
    from app import config, gmail, main, security, store
    importlib.reload(gmail)
    monkeypatch.setattr(config, "GMAIL_POLL_MINUTES", 0)
    for name, value in (("APP_PASSWORD", ""), ("APP_USERNAME", "admin"), ("TASK_TOKEN", ""), ("ON_CATALYST", False)):
        monkeypatch.setattr(config, name, value)  # independent of the developer's .env
    importlib.reload(main)
    # run background work inline so the test can see the result
    monkeypatch.setattr(store, "spawn", lambda fn, *a: fn(*a))
    return TestClient(main.app), config, pipeline


# ---------------------------------------------------------------- OAuth state
def test_state_signed_and_checked(monkeypatch):
    from app import config, security
    monkeypatch.setattr(config, "APP_SECRET", "s3cret")
    s = security.new_state("xero")
    assert security.check_state(s, "xero")
    assert not security.check_state(s, "gmail")  # wrong purpose
    assert not security.check_state(s[:-1] + ("0" if s[-1] != "0" else "1"), "xero")  # tampered
    assert not security.check_state("forged", "xero")
    monkeypatch.setattr(config, "APP_SECRET", "other")  # signed by someone else
    assert not security.check_state(s, "xero")


def test_state_expires(monkeypatch):
    from app import security
    s = security.new_state("xero")
    monkeypatch.setattr(time, "time", lambda: int(s.split(".")[1]) + 601)
    assert not security.check_state(s, "xero")


# ---------------------------------------------------------------- login
def test_laptop_without_password_is_open(web):
    client, config, _ = web
    assert client.get("/").status_code == 200


def test_password_required_when_set(web, monkeypatch):
    client, config, _ = web
    monkeypatch.setattr(config, "APP_PASSWORD", "pw")
    assert client.get("/").status_code == 401
    assert client.get("/", headers=basic("admin", "nope")).status_code == 401
    assert client.get("/", headers=basic("eve", "pw")).status_code == 401
    assert client.get("/", headers=basic("admin", "pw")).status_code == 200
    assert client.get("/pdf/abc").status_code == 401
    assert client.get("/healthz").status_code == 200


def test_catalyst_without_password_is_locked(web, monkeypatch):
    client, config, _ = web
    monkeypatch.setattr(config, "ON_CATALYST", True)
    r = client.get("/")
    assert r.status_code == 503 and "APP_PASSWORD" in r.text


def test_cross_site_form_refused(web, monkeypatch):
    client, config, _ = web
    monkeypatch.setattr(config, "APP_PASSWORD", "pw")
    h = basic("admin", "pw")
    assert client.post("/gmail/disconnect", headers={**h, "Origin": "https://evil.example"}).status_code == 403
    assert client.post("/gmail/disconnect", headers={**h, "Sec-Fetch-Site": "cross-site"}).status_code == 403
    ok = client.post("/gmail/disconnect", headers={**h, "Origin": "http://testserver"}, follow_redirects=False)
    assert ok.status_code == 303
    # behind Catalyst the Host header is internal; the public address must still be accepted
    monkeypatch.setattr(config, "PUBLIC_BASE_URL", "https://inv-1.development.catalystappsail.com")
    ok = client.post("/gmail/disconnect", headers={**h, "Origin": "https://inv-1.development.catalystappsail.com",
                                                   "Host": "127.0.0.1:9000"}, follow_redirects=False)
    assert ok.status_code == 303


def test_task_endpoint_needs_token(web, monkeypatch):
    client, config, _ = web
    monkeypatch.setattr(config, "APP_PASSWORD", "pw")
    assert client.post("/tasks/gmail-check").status_code == 401  # no token configured: always refused
    monkeypatch.setattr(config, "TASK_TOKEN", "tok")
    assert client.post("/tasks/gmail-check", headers={"X-Task-Token": "bad"}).status_code == 401
    r = client.post("/tasks/gmail-check", headers={"X-Task-Token": "tok"})
    assert r.status_code == 200 and r.json() == {"started": False}  # Gmail not connected


# ---------------------------------------------------------------- upload in the background
def test_upload_processed_in_background(web):
    client, config, pipeline = web
    pdf = (ROOT / "samples" / "1_sparky_clean.pdf").read_bytes()
    r = client.post("/upload", files={"file": ("1_sparky_clean.pdf", pdf, "application/pdf")}, follow_redirects=False)
    assert r.status_code == 303
    item_id = r.headers["location"].rsplit("/", 1)[1]
    assert pipeline.load(item_id)["status"] == "pending"
    assert client.get(f"/pdf/{item_id}").content == pdf
    assert client.get("/pdf/..%2Fledger").status_code == 404


def test_inbox_ignores_files_from_older_versions(web):
    client, config, pipeline = web
    pipeline.receive(b"%PDF-1.4", "x.pdf")
    (config.DATA_DIR / "inbox" / "old.meta.json").write_text('{"original_name": "a.pdf"}')
    assert client.get("/").status_code == 200 and len(pipeline.list_items()) == 1


def test_processing_page_refreshes(web):
    client, config, pipeline = web
    item = pipeline.receive(b"%PDF-1.4", "x.pdf")
    assert "refresh" in client.get(f"/review/{item['id']}").text


# ---------------------------------------------------------------- Stratus
class FakeAPIError(Exception):
    def __init__(self, status):
        self.http_status_code = status


class FakeBucket:
    def __init__(self):
        self.objects = {}

    def get_object(self, key):
        if key not in self.objects:
            raise FakeAPIError(404)
        return self.objects[key]

    def put_object(self, key, body, options=None):
        assert options["overwrite"] == "true"
        self.objects[key] = body
        return True

    def delete_object(self, key):
        self.objects.pop(key, None)

    def list_iterable_objects(self, prefix=None):
        for k in sorted(self.objects):
            if k.startswith(prefix or ""):
                yield types.SimpleNamespace(_key=k)


@pytest.fixture()
def stratus(monkeypatch):
    bucket, seen = FakeBucket(), {}

    def initialize(req=None, scope=None):
        seen["headers"], seen["scope"] = req.headers, scope
        return types.SimpleNamespace(stratus=lambda: types.SimpleNamespace(bucket=lambda name: bucket))

    sdk = types.ModuleType("zcatalyst_sdk")
    sdk.initialize = initialize
    exc = types.ModuleType("zcatalyst_sdk.exceptions")
    exc.CatalystAPIError = FakeAPIError
    monkeypatch.setitem(sys.modules, "zcatalyst_sdk", sdk)
    monkeypatch.setitem(sys.modules, "zcatalyst_sdk.exceptions", exc)
    from app import store
    return store, store.StratusStore("invoices"), bucket, seen


def test_stratus_store(stratus):
    store, s, bucket, seen = stratus
    token = store.catalyst_headers.set({"x-zc-admin-cred-token": "t"})
    try:
        assert s.get_bytes("tokens.json") is None
        s.put_bytes("inbox/a.json", b"{}")
        s.put_bytes("inbox/a.pdf", b"%PDF")
        s.put_bytes("ledger.json", b"{}")
        assert s.get_bytes("inbox/a.pdf") == b"%PDF"
        assert s.keys("inbox/") == ["inbox/a.json", "inbox/a.pdf"]
        s.delete("inbox/a.pdf")
        s.delete("missing")
        assert s.keys("inbox/") == ["inbox/a.json"]
        assert seen == {"headers": {"x-zc-admin-cred-token": "t"}, "scope": "admin"}

        # background threads carry the request's credentials with them
        got = []
        store.spawn(lambda: got.append(s.get_bytes("ledger.json"))).join()
        assert got == [b"{}"]
    finally:
        store.catalyst_headers.reset(token)


def test_stratus_needs_request_context(stratus):
    store, s, *_ = stratus
    with pytest.raises(RuntimeError, match="request context"):
        s.get_bytes("x")


# ---------------------------------------------------------------- Xero refresh race
def test_refresh_race_uses_other_copys_tokens(env, monkeypatch):  # noqa: F811
    from app import xero_auth
    xero_auth._save({"refresh_token": "old", "access_token": "a0", "expires_at": 0, "tenant_id": "t"})

    def other_copy_refreshed_first(form):
        xero_auth._save({"refresh_token": "new", "access_token": "a1", "expires_at": time.time() + 1800, "tenant_id": "t"})
        raise RuntimeError("Xero token endpoint 400: invalid_grant")

    monkeypatch.setattr(xero_auth, "_token_request", other_copy_refreshed_first)
    assert xero_auth.get_session() == ("a1", "t")
