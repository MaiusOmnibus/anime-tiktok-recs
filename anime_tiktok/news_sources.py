"""Where news may come from, and how far each place is trusted.

Only the outlets below count as evidence. Anything else (Wikipedia, forums, fan accounts, aggregator blogs) can
point to a story but never prove one. Official sites of a series count when AniList lists them for that series."""
from __future__ import annotations

import html
import re
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit
from xml.etree import ElementTree

import requests

from . import config

# publishers, platforms and studios speaking about their own titles
OFFICIAL = {
    "shonenjump.com": "Shonen Jump", "shueisha.co.jp": "Shueisha", "mangaplus.shueisha.co.jp": "MANGA Plus",
    "viz.com": "VIZ Media", "yenpress.com": "Yen Press", "kodansha.us": "Kodansha", "kodansha.co.jp": "Kodansha",
    "sevenseasentertainment.com": "Seven Seas", "webtoons.com": "WEBTOON", "about.webtoon.com": "WEBTOON",
    "tapas.io": "Tapas", "tappytoon.com": "Tappytoon", "aniplex.co.jp": "Aniplex", "aniplexusa.com": "Aniplex of America",
    "toho.co.jp": "TOHO", "tohoanimation.jp": "TOHO animation", "toei-anim.co.jp": "Toei Animation",
    "mappa.co.jp": "MAPPA", "ufotable.com": "ufotable", "bones.co.jp": "Bones", "kyotoanimation.co.jp": "Kyoto Animation",
    "production-ig.co.jp": "Production I.G", "witstudio.co.jp": "WIT STUDIO", "a1p.jp": "A-1 Pictures",
    "cloverworks.co.jp": "CloverWorks", "about.netflix.com": "Netflix", "hidive.com": "HIDIVE",
    "kadokawa.co.jp": "KADOKAWA", "square-enix-games.com": "Square Enix", "prtimes.jp": "PR TIMES",
}
# outlets with their own reporting and corrections
RELIABLE = {
    "animenewsnetwork.com": "Anime News Network", "crunchyroll.com": "Crunchyroll News",
    "animecorner.me": "Anime Corner", "otakuusamagazine.com": "Otaku USA", "natalie.mu": "Natalie",
    "myanimelist.net": "MyAnimeList News", "variety.com": "Variety", "hollywoodreporter.com": "The Hollywood Reporter",
    "deadline.com": "Deadline", "polygon.com": "Polygon", "ign.com": "IGN", "oricon.co.jp": "Oricon",
    "mantan-web.jp": "MANTANWEB", "animatetimes.com": "animate Times", "siliconera.com": "Siliconera",
}
FEEDS = [
    ("Anime News Network", "https://www.animenewsnetwork.com/news/rss.xml?ann-edition=us"),
    ("Crunchyroll News", "https://cr-news-api-service.prd.crunchyrollsvc.com/v1/en-US/rss"),
    ("MyAnimeList News", "https://myanimelist.net/rss/news.xml"),
    ("Anime Corner", "https://animecorner.me/feed/"),
    ("Otaku USA", "https://otakuusamagazine.com/feed/"),
]
_down: set[str] = set()          # hosts this session can't reach; asked once only


def host(url: str) -> str:
    return re.sub(r"^www\.", "", (urlsplit(url).hostname or "").lower())


def _lookup(h: str, table: dict) -> str | None:
    return next((name for d, name in table.items() if h == d or h.endswith("." + d)), None)


def classify(url: str, series_links: list[str] = ()) -> tuple[str, str]:
    """(tier, publisher): official, reliable or other. series_links are the entry's official sites on AniList."""
    h = host(url)
    if urlsplit(url).scheme != "https" and urlsplit(url).scheme != "http":
        return "other", h
    if name := _lookup(h, OFFICIAL):
        return "official", name
    if name := _lookup(h, RELIABLE):
        # these sites also host member posts, which are not reporting
        if h.endswith("myanimelist.net") and not urlsplit(url).path.startswith("/news"):
            return "other", h
        if h.endswith("crunchyroll.com") and "/news" not in urlsplit(url).path:
            return "other", h
        return "reliable", name
    if h and h in {host(u) for u in series_links}:
        return "official", "Official site"
    return "other", h


def url_date(url: str) -> date | None:
    """The date many outlets put in the address, which can't be misremembered."""
    m = re.search(r"/(20\d\d)[/-](\d{1,2})[/-](\d{1,2})(?=[/\-]|$)", url)
    try:
        return date(*map(int, m.groups())) if m else None
    except ValueError:
        return None


def _get(url: str) -> requests.Response | None:
    h = host(url)
    if h in _down:
        return None
    try:
        r = requests.get(url, timeout=12, headers={"User-Agent": config.USER_AGENT})
        return r if r.ok else None
    except requests.RequestException:
        _down.add(h)
        return None


def plain(text: str) -> str:
    text = re.sub(r"(?is)<(script|style).*?</\1>|<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def page_text(url: str) -> str | None:
    """An article's words, or None if this session can't read it. Some sites (Crunchyroll) send an almost empty page
    that only a browser fills in; that says nothing about the article, so it counts as unread, not as a mismatch."""
    if host(url).endswith("myanimelist.net"):      # its terms forbid automated reading of pages (its news feed is fine)
        return None
    r = _get(url)
    text = plain(r.text) if r is not None else ""
    return text if len(text) >= 600 else None


def feeds() -> tuple[list[dict], list[str]]:
    """(items newest first, feeds that couldn't be reached)."""
    items, failed = [], []
    for name, url in FEEDS:
        r = _get(url)
        try:
            root = ElementTree.fromstring(r.content) if r is not None else None
        except ElementTree.ParseError:
            root = None
        if root is None:
            failed.append(name)
            continue
        for it in root.iter("item"):
            when = it.findtext("pubDate")
            try:
                at = parsedate_to_datetime(when).astimezone(timezone.utc)
            except (TypeError, ValueError):
                continue
            items.append({"title": plain(it.findtext("title") or ""), "url": (it.findtext("link") or "").strip(),
                          "publisher": name, "at": at.isoformat(timespec="minutes"),
                          "text": plain(it.findtext("description") or "")[:400]})
    return sorted(items, key=lambda i: i["at"], reverse=True), failed


def age_hours(iso: str, now: datetime) -> float:
    return (now - datetime.fromisoformat(iso)).total_seconds() / 3600
