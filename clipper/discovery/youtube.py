"""YouTube through the official Data API, or the public channel feed when there is no API key."""
from __future__ import annotations
import re, time
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime
from .. import http

API = "https://www.googleapis.com/youtube/v3/"


def _key():
    return http.load("youtube").get("api_key")


def _get(path, **p):
    return http.get(API + path, {**p, "key": _key()})


def seconds(iso):
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    return sum(int(v or 0) * k for v, k in zip(m.groups(), (86400, 3600, 60, 1))) if m else None


def per_hour(views, published):
    age = (time.time() - datetime.fromisoformat(published.replace("Z", "+00:00")).timestamp()) / 3600
    return round((views or 0) / max(1.0, age), 1)


def resolve(handle):
    """(channel id, name) for an @handle, channel URL or channel id."""
    m = re.search(r"(UC[\w-]{22})", handle)
    if m and not _key():
        return m.group(1), None
    if not _key():
        raise http.NotConnected("Add a YouTube API key, or use the channel id that starts with UC")
    name = handle.rstrip("/").rsplit("/", 1)[-1].lstrip("@")
    q = {"id": m.group(1)} if m else {"forHandle": "@" + name}
    items = _get("channels", part="snippet", **q).get("items")
    if not items:
        raise ValueError(f"no YouTube channel called {handle}")
    return items[0]["id"], items[0]["snippet"]["title"]


def _details(ids):
    out = []
    for i in range(0, len(ids), 50):
        for v in _get("videos", part="snippet,contentDetails,statistics,status", id=",".join(ids[i:i + 50])).get("items", []):
            views, s = int(v.get("statistics", {}).get("viewCount", 0)), v["snippet"]
            if s.get("liveBroadcastContent") in ("live", "upcoming"):
                continue
            out.append(dict(external_id=v["id"], title=s["title"], url=f"https://www.youtube.com/watch?v={v['id']}", published=s["publishedAt"],
                            duration=seconds(v["contentDetails"].get("duration")), views=views, trending=per_hour(views, s["publishedAt"]),
                            channel=s["channelTitle"], cc=v["status"].get("license") == "creativeCommon"))
    return out


def recent(channel_id):
    if _key():
        items = _get("playlistItems", part="contentDetails", playlistId="UU" + channel_id[2:], maxResults=20).get("items", [])
        return _details([i["contentDetails"]["videoId"] for i in items])
    xml, _ = http.request("GET", "https://www.youtube.com/feeds/videos.xml", {"channel_id": channel_id})
    return parse_feed(xml)


def parse_feed(xml):
    ns = {"a": "http://www.w3.org/2005/Atom", "y": "http://www.youtube.com/xml/schemas/2015", "m": "http://search.yahoo.com/mrss/"}
    out = []
    for e in ET.fromstring(xml).findall("a:entry", ns):
        st = e.find(".//m:statistics", ns)
        views, pub = int(st.get("views")) if st is not None else None, e.findtext("a:published", namespaces=ns)
        vid = e.findtext("y:videoId", namespaces=ns)
        out.append(dict(external_id=vid, title=e.findtext("a:title", namespaces=ns), url=f"https://www.youtube.com/watch?v={vid}", published=pub,
                        duration=None, views=views, trending=per_hour(views, pub), channel=e.findtext("a:author/a:name", namespaces=ns), cc=False))
    return out


def trending(region="US", limit=25):
    items = _get("videos", part="id", chart="mostPopular", regionCode=region, maxResults=limit).get("items", [])
    return _details([i["id"] for i in items])


def engagement(video_id):
    """Moments that viewers mention in comments ("3:42 killed me"), as [{t, weight}]."""
    if not _key():
        return []
    try:
        items = _get("commentThreads", part="snippet", videoId=video_id, order="relevance", maxResults=100, textFormat="plainText").get("items", [])
    except http.ApiError as e:
        if e.status in (403, 404):                    # comments are switched off
            return []
        raise
    return moments((i["snippet"]["topLevelComment"]["snippet"] for i in items))


def moments(comments):
    hits = Counter()
    for c in comments:
        for h, m, s in re.findall(r"(?<![\d:])(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?![\d:])", c.get("textDisplay", "")):
            hits[int(h or 0) * 3600 + int(m) * 60 + int(s)] += 1 + min(20, c.get("likeCount", 0)) / 5
    return [{"t": t, "weight": round(w, 2)} for t, w in sorted(hits.items())]
