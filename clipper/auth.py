"""Sign-in for the hosted dashboard. One owner account, password hashed with scrypt, sessions kept as hashes.

On your own computer there is no password and only that computer is served. With CLIPPER_PASSWORD set, or a
password saved earlier, every request needs a session.
"""
from __future__ import annotations
import hashlib, hmac, os, secrets, threading, time
from . import db, http

DAYS = 90
MIN = 10
_fails, _lock = {}, threading.Lock()


def _hash(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    return salt.hex() + ":" + hashlib.scrypt(password.encode(), salt=salt, n=2 ** 15, r=8, p=1, maxmem=2 ** 26).hex()


def _match(password, stored):
    return hmac.compare_digest(_hash(password, bytes.fromhex(stored.split(":")[0])), stored)


def init():
    """Takes the password from the environment. Changing it there resets a forgotten password and signs everyone out."""
    env, acc = os.environ.get("CLIPPER_PASSWORD", ""), http.load("account")
    if env and (not acc or not _match(env, acc["env"])):
        if len(env) < MIN:
            raise SystemExit(f"CLIPPER_PASSWORD needs at least {MIN} characters")
        set_password(env)
    if os.environ.get("CLIPPER_CLOUD") and not http.load("account"):
        raise SystemExit("Set CLIPPER_PASSWORD before putting Clipper online")


def set_password(pw):
    h = _hash(pw)
    http.save("account", {"password": h, "env": h})
    db.execute("DELETE FROM sessions")


def enabled() -> bool:
    return bool(os.environ.get("CLIPPER_CLOUD") or http.load("account"))


def _key(token):
    return hashlib.sha256(token.encode()).hexdigest()


class TooMany(Exception):
    pass


def _throttle(who, failed=None):
    """5 wrong passwords per address, 60 in total, every 15 minutes."""
    with _lock:
        now = time.time()
        for k in list(_fails):
            _fails[k] = [t for t in _fails[k] if t > now - 900]
            if not _fails[k]:
                del _fails[k]
        if failed:
            _fails.setdefault(who, []).append(now)
        elif failed is None and (len(_fails.get(who, [])) >= 5 or sum(map(len, _fails.values())) >= 60):
            raise TooMany("Too many wrong passwords. Try again in 15 minutes.")
        elif failed is False:
            _fails.pop(who, None)


def login(password, who, agent="") -> str:
    _throttle(who)
    acc = http.load("account")
    if not acc or not _match(password[:500], acc["password"]):
        _throttle(who, True)
        db.log("account", "a sign-in failed", "warn")
        raise ValueError("wrong password")
    _throttle(who, False)
    token, now = secrets.token_urlsafe(32), time.time()
    db.execute("DELETE FROM sessions WHERE seen<?", now - DAYS * 86400)
    db.execute("INSERT INTO sessions(key,created,seen,agent) VALUES(?,?,?,?)", _key(token), now, now, agent[:200])
    db.log("account", "signed in")
    return token


def check(token) -> bool:
    if not token:
        return False
    s = db.one("SELECT * FROM sessions WHERE key=?", _key(token))
    now = time.time()
    if not s or s["seen"] < now - DAYS * 86400:
        return False
    if now - s["seen"] > 3600:
        db.execute("UPDATE sessions SET seen=? WHERE key=?", now, s["key"])
    return True


def logout(token, everywhere=False):
    if everywhere:
        db.execute("DELETE FROM sessions")
    else:
        db.execute("DELETE FROM sessions WHERE key=?", _key(token or ""))


def change(old, new, token):
    acc = http.load("account")
    if not acc:
        raise ValueError("there is no password on this computer")
    if not _match(old, acc["password"]):
        raise ValueError("the current password is wrong")
    if len(new) < MIN:
        raise ValueError(f"use at least {MIN} characters")
    http.save("account", {**acc, "password": _hash(new)})
    db.execute("DELETE FROM sessions WHERE key!=?", _key(token or ""))      # other devices have to sign in again
    db.log("account", "password changed")
