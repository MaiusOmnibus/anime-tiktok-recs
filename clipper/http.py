"""Small HTTP client with JSON errors, plus credential files."""
from __future__ import annotations
import json, os, socket, urllib.error, urllib.parse, urllib.request
from . import config


class ApiError(Exception):
    def __init__(self, status, message, headers=None):
        super().__init__(f"HTTP {status}: {message}")
        self.status, self.body, self.headers = status, message, headers or {}


class Unreachable(Exception):
    """The request never got an answer. sent: it may have arrived all the same."""
    def __init__(self, message="", sent=True):
        super().__init__(message)
        self.sent = sent


class NotConnected(Exception):
    """No credentials for this platform yet."""


def request(method, url, params=None, headers=None, data=None, form=None, body=None, timeout=60):
    """Returns (parsed JSON or text, response headers)."""
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None}, doseq=True)
    headers = {"User-Agent": "clipper/1.0", **(headers or {})}
    if body is not None:
        data = json.dumps(body).encode(); headers.setdefault("Content-Type", "application/json; charset=UTF-8")
    elif form is not None:
        data = urllib.parse.urlencode(form).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data, headers, method=method), timeout=timeout) as r:
            raw, h = r.read(), r.headers
    except urllib.error.HTTPError as e:
        raise ApiError(e.code, e.read()[:600].decode("utf-8", "replace"), e.headers) from None
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        raise Unreachable(f"{urllib.parse.urlsplit(url).netloc}: {getattr(e, 'reason', e)}",
                          not isinstance(getattr(e, "reason", e), (socket.gaierror, ConnectionRefusedError))) from None
    try:
        return json.loads(raw), h
    except ValueError:
        return raw.decode("utf-8", "replace"), h


def get(url, params=None, headers=None):
    return request("GET", url, params, headers)[0]


def load(name) -> dict:
    p = config.dirs()["credentials"] / f"{name}.json"
    return json.loads(p.read_text()) if p.exists() else {}


def save(name, values: dict):
    p = config.dirs()["credentials"] / f"{name}.json"
    fd = os.open(str(p) + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(values, f)
    os.replace(str(p) + ".tmp", p)
