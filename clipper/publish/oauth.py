"""Connects accounts with each platform's normal sign-in page. Tokens stay in the credentials folder."""
from __future__ import annotations
import base64, hashlib, secrets, time, urllib.parse
from .. import http

GRAPH = "https://graph.facebook.com/v23.0/"
CONF = {
    "youtube": dict(auth="https://accounts.google.com/o/oauth2/v2/auth", token="https://oauth2.googleapis.com/token", id="client_id",
                    scope="https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly https://www.googleapis.com/auth/yt-analytics.readonly",
                    extra={"access_type": "offline", "prompt": "consent"}),
    "tiktok": dict(auth="https://www.tiktok.com/v2/auth/authorize/", token="https://open.tiktokapis.com/v2/oauth/token/", id="client_key",
                   scope="user.info.basic,video.upload,video.publish,video.list", extra={}),
    # only for downloading clips of your own channel
    "twitch": dict(auth="https://id.twitch.tv/oauth2/authorize", token="https://id.twitch.tv/oauth2/token", id="client_id", scope="channel:manage:clips editor:manage:clips", extra={}),
    "meta": dict(auth="https://www.facebook.com/v23.0/dialog/oauth", token=GRAPH + "oauth/access_token", id="client_id",
                 scope="pages_show_list,pages_read_engagement,pages_manage_posts,instagram_basic,instagram_content_publish,instagram_manage_insights,read_insights", extra={}),
}
_pending = {}


def account(platform):
    return "meta" if platform in ("instagram", "facebook") else platform


def start(platform, redirect):
    c, app = CONF[platform], http.load(platform)
    if not app.get("client_id") or not app.get("client_secret"):
        raise http.NotConnected(f"Save the {platform} app's client id and secret first")
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    _pending[state] = (platform, verifier, redirect, time.time())
    digest = hashlib.sha256(verifier.encode()).digest()
    # TikTok's desktop flow wants the challenge in hex; everyone else follows the standard
    challenge = digest.hex() if platform == "tiktok" else base64.urlsafe_b64encode(digest).decode().rstrip("=")
    q = {c["id"]: app["client_id"], "redirect_uri": redirect, "response_type": "code", "scope": c["scope"], "state": state, **c["extra"]}
    if platform not in ("meta", "twitch"):
        q |= {"code_challenge": challenge, "code_challenge_method": "S256"}
    return c["auth"] + "?" + urllib.parse.urlencode(q)


def finish(state, code):
    platform, verifier, redirect, at = _pending.pop(state, (None, None, None, 0))
    if not platform or time.time() - at > 900:
        raise ValueError("this sign-in has expired; start again")
    c, app = CONF[platform], http.load(platform)
    form = {c["id"]: app["client_id"], "client_secret": app["client_secret"], "code": code, "redirect_uri": redirect, "grant_type": "authorization_code"}
    if platform not in ("meta", "twitch"):
        form["code_verifier"] = verifier
    t, _ = http.request("POST", c["token"], form=form)
    if "access_token" not in t:
        raise ValueError(f"{platform} did not return a token")
    if platform == "meta":                            # swap for a long-lived token, then use the page's own token
        t = http.get(c["token"], {"grant_type": "fb_exchange_token", "client_id": app["client_id"], "client_secret": app["client_secret"], "fb_exchange_token": t["access_token"]})
        pages = http.get(GRAPH + "me/accounts", {"fields": "id,name,access_token,instagram_business_account", "access_token": t["access_token"]})["data"]
        if not pages:
            raise ValueError("this account manages no Facebook Page")
        p = pages[0]
        http.save("meta_token", {"access_token": p["access_token"], "page_id": p["id"], "name": p["name"], "ig_id": p.get("instagram_business_account", {}).get("id")})
    else:
        _keep(platform, t)
    return platform


def _keep(platform, t, old=None):
    http.save(platform + "_token", {**(old or {}), **t, "until": time.time() + float(t.get("expires_in", 3600)) - 120})


def token(platform) -> dict:
    platform = account(platform)
    t = http.load(platform + "_token")
    if not t:
        raise http.NotConnected(f"{platform} is not connected")
    if platform != "meta" and t["until"] < time.time():
        c, app = CONF[platform], http.load(platform)
        new, _ = http.request("POST", c["token"], form={c["id"]: app["client_id"], "client_secret": app["client_secret"], "grant_type": "refresh_token", "refresh_token": t["refresh_token"]})
        if "access_token" not in new:
            raise http.NotConnected(f"{platform} needs to be connected again")
        _keep(platform, new, t)
        t = http.load(platform + "_token")
    return t


def connected(platform):
    if platform == "export":
        return True
    t = http.load(account(platform) + "_token")
    return bool(t and (platform != "instagram" or t.get("ig_id")))
