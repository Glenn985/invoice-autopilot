"""Where the app keeps its data.

- STORAGE=local (default): files under data/, as before. Used on a laptop and in tests.
- STORAGE=stratus: a Zoho Catalyst Stratus bucket. Used on Catalyst AppSail, where the
  local disk is wiped whenever the app goes idle and several copies of the app may run.

Keys look like file paths: "tokens.json", "inbox/ab12cd34ef.pdf".
"""
import contextvars
import json
import os
import threading

from . import config

# Catalyst puts its credentials in the headers of every request it forwards to the app.
# main.py stores them here per request; background work copies the context (see spawn()).
catalyst_headers: contextvars.ContextVar[dict | None] = contextvars.ContextVar("catalyst_headers", default=None)


class LocalStore:
    def _path(self, key: str):
        return config.DATA_DIR / key

    def get_bytes(self, key: str) -> bytes | None:
        p = self._path(key)
        return p.read_bytes() if p.exists() else None

    def put_bytes(self, key: str, data: bytes) -> None:
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # tokens live here
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, p)  # atomic: readers never see half a file

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def keys(self, prefix: str) -> list[str]:
        d = self._path(prefix)
        folder, start = (d, "") if prefix.endswith("/") else (d.parent, d.name)
        if not folder.exists():
            return []
        rel = prefix[: len(prefix) - len(start)]
        return [rel + p.name for p in folder.iterdir()
                if p.is_file() and p.name.startswith(start) and not p.name.endswith(".tmp")]


class _HeaderCarrier:
    def __init__(self, headers: dict):
        self.headers = headers


class StratusStore:
    def __init__(self, bucket_name: str):
        if not bucket_name:
            raise RuntimeError("STORAGE=stratus needs STRATUS_BUCKET set to the bucket's name.")
        self.bucket_name = bucket_name

    def _bucket(self):
        import zcatalyst_sdk  # only installed for the Catalyst build

        headers = catalyst_headers.get()
        if not headers:
            raise RuntimeError("No Catalyst request context. Stratus can only be used while handling a request.")
        # The SDK keeps credentials per thread, so initialise in whichever thread is running now.
        app = zcatalyst_sdk.initialize(req=_HeaderCarrier(headers), scope="admin")
        return app.stratus().bucket(self.bucket_name)

    def get_bytes(self, key: str) -> bytes | None:
        from zcatalyst_sdk.exceptions import CatalystAPIError

        try:
            return self._bucket().get_object(key)
        except CatalystAPIError as e:
            if e.http_status_code == 404:
                return None
            raise

    def put_bytes(self, key: str, data: bytes) -> None:
        self._bucket().put_object(key, data, {"overwrite": "true", "content_type": _content_type(key)})

    def delete(self, key: str) -> None:
        from zcatalyst_sdk.exceptions import CatalystAPIError

        try:
            self._bucket().delete_object(key)
        except CatalystAPIError as e:
            if e.http_status_code != 404:
                raise

    def keys(self, prefix: str) -> list[str]:
        # StratusObject keeps its key in _key; the listing has no public accessor for it.
        return [o._key for o in self._bucket().list_iterable_objects(prefix=prefix)]


def _content_type(key: str) -> str:
    return "application/pdf" if key.endswith(".pdf") else "application/json"


_store = None
_store_lock = threading.Lock()


def get():
    global _store
    with _store_lock:
        if _store is None:
            _store = StratusStore(config.STRATUS_BUCKET) if config.STORAGE == "stratus" else LocalStore()
        return _store


def get_json(key: str, default=None):
    raw = get().get_bytes(key)
    return json.loads(raw) if raw is not None else ({} if default is None else default)


def put_json(key: str, data) -> None:
    get().put_bytes(key, json.dumps(data, indent=2, default=str).encode())


def spawn(fn, *args) -> threading.Thread:
    """Run fn in a background thread that can still reach storage (it inherits the request context)."""
    ctx = contextvars.copy_context()
    t = threading.Thread(target=ctx.run, args=(fn, *args), daemon=True)
    t.start()
    return t
