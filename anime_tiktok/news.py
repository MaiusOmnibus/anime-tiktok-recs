"""News: finding, checking, remembering and choosing stories.

  news scan   --db FILE               new items from the feeds and AniList that aren't covered yet
  news check  stories.json --db FILE  verifies researched stories; only passed ones can be used
  news plan   --db FILE               which news post is due now, if any
  news build  --db FILE               makes that post with the existing slides, video and Drive steps

A story passes only if its evidence supports every part of it: who said it, when, the series, the dates and the
numbers. Recommendations keep their own history (data/history.json); news never touches it."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path
from zoneinfo import ZoneInfo

from . import anilist, config, info as info_mod, media as media_mod, news_sources as src, settings

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
          "December"]
ZONE = ZoneInfo("America/Chicago")          # the Buffer account's timezone
# event: (slide label, importance, words the evidence must contain, words a headline may only use for this event)
EVENTS = {
    "new-season": ("New season", 30, r"season|cour|part \d|sequel|second|third|continu", None),
    "adaptation": ("Anime adaptation", 32, r"adapt|anime", None),
    "movie": ("New movie", 28, r"movie|film", None),
    "release-date": ("Release date", 24, r"premier|debut|release|air|launch|begin|start|open|schedul", None),
    "trailer": ("New trailer", 16, r"trailer|teaser|\bpv\b|promo|video|visual", None),
    "delay": ("Delayed", 34, r"delay|postpon|push|resched", r"delay|postpon|pushed back"),
    "cancellation": ("Cancelled", 36, r"cancel|discontinu|axed", r"cancel|axed"),
    "hiatus": ("On hiatus", 26, r"hiatus|break|pause|suspend", r"hiatus|on (a )?break"),
    "return": ("Returning", 26, r"return|resum|back|restart", r"returning|resum|comes? back|is back"),
    "ending": ("Ending", 28, r"end|final|conclu|last", r"ending|ends|final chapter"),
    "new-series": ("New series", 18, r"new|launch|start|debut", None),
    "license": ("English release", 14, r"licen|english|acquir", None),
    "industry": ("Industry news", 20, r".", None),
}
BAIT = (r"you won'?t believe|shock|insane|mind.?blow|gone wrong|no one expected|broke the internet|must see|"
        r"!!|\?\?|100%|guaranteed|exposed|secretly|destroyed")
RUMOR_WORDS = r"\brumou?r|\bleak|reportedly|allegedly|insider|unconfirmed|speculat"
FRESH_DAYS, KEEP_DAYS = 3, 7               # a single story / a recap may be this old
BREAKING = 45                              # importance needed for a post of its own
MAJOR = 60                                 # and, while a day old at most, to go out even when news has had its share of the week
LIMITS = {"headline": 70, "summary": 220, "detail": 110}


# --------------------------------------------------------------------------- database

def load_db(path: str | None) -> dict[str, dict]:
    """The dashboard's `news` collection: a db_list file (one JSON object per line) or a {id: record} file."""
    if not path or not Path(path).exists():
        return {}
    text = Path(path).read_text()
    try:
        whole = json.loads(text)
        if isinstance(whole, dict) and "data" not in whole:
            return {k: v for k, v in whole.items() if isinstance(v, dict)}
    except json.JSONDecodeError:
        pass
    db = {}
    for line in text.splitlines():
        if line.strip().startswith("{"):
            row = json.loads(line)
            db[row["id"]] = {**row["data"], "_version": row["version"]}
    return db


def write_records(records: dict[str, dict], db: dict[str, dict]) -> list[dict]:
    """One file per record, in the form db_write_files takes."""
    out = config.OUTPUT_DIR / "news" / "records"
    out.mkdir(parents=True, exist_ok=True)
    files = []
    for key, rec in records.items():
        clean = {k: v for k, v in rec.items() if not k.startswith("_")}
        (out / f"{key}.json").write_text(json.dumps(clean, ensure_ascii=False))
        f = {"op": "set", "path": f"news/{key}", "file_path": str(out / f"{key}.json")}
        if db.get(key, {}).get("_version"):
            f["ifVersion"] = db[key]["_version"]
        files.append(f)
    return files


def stories(db: dict) -> dict[str, dict]:
    return {k: v for k, v in db.items() if v.get("kind") == "story"}


def news_posts(db: dict) -> dict[str, dict]:
    return {k: v for k, v in db.items() if v.get("kind") == "post"}


# --------------------------------------------------------------------------- checking

def _norm(s: str) -> str:
    return re.sub(r"[\W_]+", " ", (s or "").lower()).strip()


def release_text(r: dict | None) -> str:
    if not r or not r.get("year"):
        return ""
    if r.get("day"):
        return f"{MONTHS[r['month'] - 1]} {r['day']}, {r['year']}"
    if r.get("month"):
        return f"{MONTHS[r['month'] - 1]} {r['year']}"
    return f"{r['season'].capitalize()} {r['year']}" if r.get("season") else str(r["year"])


def _date_in(text: str, r: dict) -> bool:
    """Whether some text states a release date at least as exactly as we want to show it."""
    t = text.lower()
    if r.get("month"):
        name = MONTHS[r["month"] - 1].lower()
        ok = rf"\b{name[:3]}(?:{name[3:]})?\b\.?" if name != "may" else r"\bmay\b"
        if r.get("day"):
            d = rf"0?{r['day']}(?:st|nd|rd|th)?\b"
            return bool(re.search(rf"{ok}\s+{d}|\b{d}\s+(?:of\s+)?{ok}|{r['year']}[-/]0?{r['month']}[-/]0?{r['day']}\b", t))
        return bool(re.search(ok, t))
    if r.get("season"):
        return r["season"].lower().replace("autumn", "fall") in t.replace("autumn", "fall")
    return str(r["year"]) in t


def check_release(r: dict, entry: dict | None, evidence: str) -> tuple[dict | None, str]:
    """The release date to show, or why it can't be shown."""
    try:
        if r.get("day"):
            date(r["year"], r["month"], r["day"])
        elif r.get("month") and not 1 <= r["month"] <= 12:
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return None, "the release date isn't a real date"
    known = (entry or {}).get("startDate") or {}
    upcoming = (entry or {}).get("status") == "NOT_YET_RELEASED"
    stated = _date_in(evidence, r)
    if upcoming and known.get("year"):
        if known["year"] != r["year"]:
            return None, f"AniList says {release_text(known)}, not {release_text(r)}"
        if r.get("month") and known.get("month"):
            if r.get("day") and known.get("day"):
                a, b = date(r["year"], r["month"], r["day"]), date(known["year"], known["month"], known["day"])
                if abs((a - b).days) > 1:
                    return None, f"AniList says {release_text(known)}, not {release_text(r)}"
                # Japanese late-night slots: "January 18 at 24:00" is January 19
                return ({**r, "month": b.month, "day": b.day}, "") if stated or a == b else (None, "no source states that date")
            if known["month"] != r["month"]:
                return None, f"AniList says {release_text(known)}, not {release_text(r)}"
            if not r.get("day"):
                return r, ""
    return (r, "") if stated else (None, f"no source states {release_text(r)}")


def corroborated(event: str, entry: dict | None, release: dict | None) -> bool:
    """Whether AniList independently agrees that this happened."""
    if not entry:
        return False
    st, start = entry.get("status"), entry.get("startDate") or {}
    if event in ("new-season", "adaptation", "movie", "trailer", "release-date") and entry.get("type") != "ANIME":
        return False
    return {"new-season": st == "NOT_YET_RELEASED", "adaptation": st == "NOT_YET_RELEASED",
            "movie": st == "NOT_YET_RELEASED" and entry.get("format") == "MOVIE",
            "trailer": bool(entry.get("trailer")) and st != "FINISHED",
            "release-date": bool(release) and st == "NOT_YET_RELEASED" and start.get("year") == release.get("year")
            and (not release.get("month") or start.get("month") == release["month"]),
            "hiatus": st == "HIATUS", "cancellation": st == "CANCELLED",
            "ending": st == "FINISHED"}.get(event, False)


def _names(entry: dict) -> list[str]:
    t = entry.get("title") or {}
    return [n for n in [t.get("english"), t.get("romaji"), t.get("native"), *(entry.get("synonyms") or [])] if n]


def _core(name: str) -> str:
    """A title without its season wording, to compare a series across seasons."""
    return re.sub(r"\b(season|part|cour)\s*\d+\b|\b\d+(st|nd|rd|th)\s+(season|cour)\b|\bthe animation\b", "",
                  _norm(name)).strip()


def _seasons(text: str) -> set[int]:
    t = text.lower()
    out = {int(n) for n in re.findall(r"\bseason\s*(\d+)\b", t)} | {int(n) for n in re.findall(r"\b(\d+)(?:st|nd|rd|th)\s+season\b", t)}
    words = ["first", "second", "third", "fourth", "fifth", "sixth"]
    return out | {i + 1 for i, w in enumerate(words) if re.search(rf"\b{w}\s+season\b", t)}


def check(story: dict, db: dict, now: datetime) -> tuple[dict | None, list[str]]:
    """(the record to keep, problems). Any problem means the story isn't used."""
    bad: list[str] = []
    event = story.get("event")
    if event not in EVENTS:
        return None, [f"unknown event {event!r}; use one of {', '.join(EVENTS)}"]
    label, weight, need, only = EVENTS[event]
    head, summary = " ".join((story.get("headline") or "").split()), " ".join((story.get("summary") or "").split())
    details = [" ".join(d.split()) for d in story.get("details") or []][:3]
    for name, text in [("headline", head), ("summary", summary)]:
        if not text or len(text) > LIMITS[name]:
            bad.append(f"the {name} must be 1 to {LIMITS[name]} characters")
    if any(len(d) > LIMITS["detail"] for d in details):
        bad.append(f"a detail is over {LIMITS['detail']} characters")

    # the series, and with it the picture
    entry = None
    if story.get("anilist_id"):
        entry = anilist.get_media(int(story["anilist_id"]))
        if not entry:
            bad.append("no such AniList entry")
        else:
            if entry.get("isAdult") or "Ecchi" in (entry.get("genres") or []):
                bad.append("not suitable for a general audience")
            if _norm(story.get("series")) not in {_norm(n) for n in _names(entry)}:
                bad.append(f"the AniList entry is {_names(entry)[0]!r}, not {story.get('series')!r}")
            if story.get("media") and media_mod.of(entry).key != story["media"]:
                bad.append(f"AniList lists it as {media_mod.of(entry).noun.lower()}")
    elif event != "industry":
        bad.append("needs the series' anilist_id, so the picture is of the right series")

    # who says so
    links = [l["url"] for l in (entry or {}).get("externalLinks") or [] if l.get("type") == "INFO"]
    quotes, tiers, kept, days = [], {}, [], []
    for s in story.get("sources") or []:
        url, quote = s.get("url") or "", " ".join((s.get("quote") or "").split())
        tier, publisher = src.classify(url, links)
        if tier == "other":
            continue                                   # may be read, but proves nothing
        try:
            day = date.fromisoformat(s.get("date") or "")
        except ValueError:
            bad.append(f"{publisher}: needs the article's date")
            continue
        if (in_url := src.url_date(url)) and abs((in_url - day).days) > 1:
            bad.append(f"{publisher}: the article is from {in_url}, not {day}")
        if len(quote) < 20:
            bad.append(f"{publisher}: needs the sentence that supports the story")
            continue
        page = src.page_text(url)
        if page is not None and _norm(quote) not in _norm(page):
            bad.append(f"{publisher}: that sentence isn't on the page")
        quotes.append(quote)
        days.append(day)
        tiers.setdefault(publisher, tier)
        kept.append({"url": url, "publisher": publisher, "tier": tier, "date": day.isoformat(), "quote": quote[:400],
                     "read": page is not None})
    evidence = " ".join(quotes)
    rumor = story.get("status") == "rumor" or bool(re.search(RUMOR_WORDS, evidence, re.I))
    if not re.search(need, evidence, re.I):
        bad.append(f"no source sentence says anything about {label.lower()}")
    if entry and quotes:
        # each story must be about this series, whichever season's entry it uses
        cores = {_core(n) for n in _names(entry)} - {""}
        cores |= {c.split(" the ")[0] for c in cores if len(c.split(" the ")[0]) > 5}
        if not any(c and c in _norm(evidence) for c in cores if re.search("[a-z]", c)):
            bad.append("no source sentence names the series")

    # when
    announced = None
    try:
        announced = date.fromisoformat(story.get("announced") or "")
    except ValueError:
        bad.append("needs the announcement date")
    today = now.astimezone(ZONE).date()
    if announced:
        if announced > today + timedelta(days=1):       # it is already tomorrow in Japan
            bad.append("the announcement date is in the future")
        if (today - announced).days > KEEP_DAYS:
            bad.append(f"announced {announced}, which is no longer news")
        if days and abs((min(days) - announced).days) > 2:
            bad.append(f"the first source is from {min(days)}, not {announced}")

    release = story.get("release")
    if release:
        release, why = check_release(release, entry, evidence)
        if why:
            bad.append(why)
    elif event == "release-date":
        bad.append("a release date story needs the date")

    # enough proof
    read = any(s["read"] and s["tier"] == "official" for s in kept)
    agrees = corroborated(event, entry, release)
    if not rumor and not (read or len(tiers) >= 2 or (tiers and agrees)):
        bad.append("needs an official page, two reliable outlets, or one that AniList agrees with")
    if not tiers:
        bad.append("no official or reliable source")

    # the words we would publish
    ours = " ".join([head, summary, *details])
    facts = " ".join([evidence, *(_names(entry) if entry else []), release_text(release),
                      release_text((entry or {}).get("startDate")), str(announced or ""),
                      f"{MONTHS[announced.month - 1]} {announced.day}" if announced else ""])
    for n in set(re.findall(r"\d+", ours)):
        if not re.search(rf"(?<!\d)0*{int(n)}(?!\d)", facts) and not (int(n) in _seasons(facts)):
            bad.append(f"the number {n} isn't in any source")
    for m in MONTHS:
        if re.search(rf"\b{m}\b", ours) and not re.search(rf"\b{m[:3]}", facts, re.I):
            bad.append(f"{m} isn't in any source")
    if extra := _seasons(ours) - _seasons(facts):
        bad.append(f"season {min(extra)} isn't in any source")
    nothing = r"\bno (?:\w+ ){0,3}(?:date|window|details|reason)\b|(?:hasn't|haven't|not|yet to)(?: yet)?(?: been| be)? (?:announce|reveal|confirm|given|said|shar)"
    if re.search(nothing, ours, re.I) and not re.search(nothing, evidence, re.I):
        bad.append("says something isn't known yet, which no source says")
    if re.search(BAIT, ours, re.I):
        bad.append("clickbait wording")
    for other, (_, _, _, words) in EVENTS.items():
        if words and other != event and re.search(rf"\b(?:{words})", head, re.I) and not re.search(words, evidence, re.I):
            bad.append(f"the headline suggests {other}, which no source says")
    if re.search(r"\btrailer\b", head, re.I) and not re.search(r"trailer|teaser|\bpv\b|promo\w* video", evidence, re.I):
        bad.append("the headline mentions a trailer no source mentions")
    if announced and re.search(r"\bjust\b|\btoday\b|\bbreaking\b", head, re.I) and (today - announced).days > 1:
        bad.append("'just', 'today' and 'breaking' are only for the last day")
    if rumor:
        if re.search(r"official|confirm|announced", head, re.I):
            bad.append("a rumor can't be called official, confirmed or announced")
        if not settings.current["newsRumors"]:
            bad.append("rumors are switched off")

    franchise = sorted(info_mod.franchise_ids(entry)) if entry else []
    rec = {"kind": "story", "event": event, "status": "rumor" if rumor else "confirmed", "series": story.get("series") or "",
           "anilist_id": (entry or {}).get("id"), "media": media_mod.of(entry).key if entry else story.get("media") or "mixed",
           "headline": head, "summary": summary, "details": details, "announced": announced.isoformat() if announced else "",
           "release": release, "sources": kept, "franchise": franchise, "posts": [],
           "agreesWithAniList": agrees, "foundAt": now.astimezone(timezone.utc).isoformat(timespec="seconds")}
    rec["score"] = importance(rec, entry, weight)
    if twin := duplicate(rec, db):
        bad.append(f"already covered: {db[twin].get('headline')!r}")
    return rec, bad


def importance(rec: dict, entry: dict | None, weight: int) -> int:
    """0 to about 80: what happened, how many people follow the series, how well it is sourced."""
    reach = 0.0
    if entry:
        pop = entry.get("popularity") or 0
        # a new season has few followers yet; its earlier seasons show the real audience
        for e in (entry.get("relations") or {}).get("edges") or []:
            if e["relationType"] in ("PREQUEL", "SOURCE", "PARENT", "ADAPTATION"):
                pop = max(pop, (anilist.get_media(e["node"]["id"]) or {}).get("popularity") or 0)
        reach = min(1.0, pop / media_mod.of(entry).popular)
    return round(weight + 32 * reach ** 0.6 + 4 * (len({s["publisher"] for s in rec["sources"]}) - 1)
                 - (15 if rec["status"] == "rumor" else 0))


def story_id(rec: dict) -> str:
    base = f"{rec['franchise'][0] if rec['franchise'] else _norm(rec['headline'])}|{rec['event']}|{release_text(rec['release'])}|{rec['announced']}"
    return f"{rec['announced']}-{hashlib.sha1(base.encode()).hexdigest()[:8]}"


def duplicate(rec: dict, db: dict) -> str | None:
    """The id of the same announcement, if it is already in the database."""
    urls = {s["url"].split("?")[0].rstrip("/") for s in rec["sources"]}
    for key, old in stories(db).items():
        if old.get("status") == "rumor" and rec["status"] == "confirmed":
            continue                                   # confirming a rumor is news
        gap = abs((date.fromisoformat(rec["announced"]) - date.fromisoformat(old["announced"])).days) \
            if rec["announced"] and old.get("announced") else 0
        same = set(rec["franchise"]) & set(old.get("franchise") or [])
        if same and rec["event"] == old["event"]:
            moved = rec["release"] and old.get("release") and release_text(rec["release"]) != release_text(old["release"])
            if not moved and gap <= (10 if rec["event"] == "trailer" else 120):
                return key
        # one announcement told as another kind of event ("season 2" and "season 2's date")
        if same and gap <= 2 and rec["event"] not in ("delay", "cancellation"):
            return key
        if not rec["franchise"] and urls & {s["url"].split("?")[0].rstrip("/") for s in old.get("sources") or []}:
            return key
        if gap <= 30 and SequenceMatcher(None, _norm(rec["headline"]), _norm(old["headline"])).ratio() > 0.88:
            return key
    return None


def check_file(path: str, db_path: str | None, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    db = load_db(db_path)
    raw = json.loads(Path(path).read_text())
    passed, refused = {}, []
    for s in raw["stories"] if isinstance(raw, dict) else raw:
        rec, bad = check(s, {**db, **passed}, now)
        if bad:
            refused.append({"headline": s.get("headline"), "why": bad})
        else:
            passed[story_id(rec)] = rec
    save_local({**db, **passed})
    return {"passed": {k: f"{v['headline']} [{v['score']}]" for k, v in passed.items()}, "refused": refused,
            "files": write_records(passed, db)}


def save_local(db: dict) -> Path:
    """The merged database for the next command in the same run."""
    out = config.OUTPUT_DIR / "news" / "db.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(db, ensure_ascii=False))
    return out


# --------------------------------------------------------------------------- finding

def scan(db_path: str | None, now: datetime | None = None, hours: int = 30) -> dict:
    """What might be new. These are leads: each still needs `news check`."""
    now = now or datetime.now(timezone.utc)
    db = load_db(db_path)
    seen = {s["url"].split("?")[0].rstrip("/") for r in db.values() for s in r.get("sources") or []}
    items, failed = src.feeds()
    fresh = [i for i in items if src.age_hours(i["at"], now) <= hours and i["url"].split("?")[0].rstrip("/") not in seen]
    q = """query($s:Int){ a: Page(perPage:25){ media(type:ANIME, status:NOT_YET_RELEASED, isAdult:false, sort:TRENDING_DESC){ ...f } }
      b: Page(perPage:15){ media(type:MANGA, status_in:[HIATUS, CANCELLED], isAdult:false, sort:TRENDING_DESC){ ...f } }
      c: Page(perPage:15){ media(type:ANIME, isAdult:false, sort:ID_DESC, popularity_greater:$s){ ...f } } }
      fragment f on Media { id type countryOfOrigin status format popularity title{english romaji} startDate{year month day}
        trailer{id site} siteUrl }"""
    data = anilist.gql(q, {"s": 300}, cache=False)
    covered = {i for s in stories(db).values() for i in s.get("franchise") or []}
    brief = lambda m: {"anilist_id": m["id"], "media": media_mod.of(m).key, "series": m["title"]["english"] or m["title"]["romaji"],
                       "status": m["status"], "release": release_text(m["startDate"]), "popularity": m["popularity"],
                       "trailer": bool(m["trailer"]), "covered": m["id"] in covered}
    return {"now": now.isoformat(timespec="minutes"), "feed_items": fresh[:60], "feeds_unreachable": failed,
            "trending_upcoming": [brief(m) for m in data["a"]["media"]],
            "newly_listed": [brief(m) for m in data["c"]["media"]],
            "comics_on_hiatus_or_cancelled": [brief(m) for m in data["b"]["media"]],
            "covered_last_week": [s["headline"] for s in stories(db).values()
                                  if s["announced"] >= (now.date() - timedelta(days=7)).isoformat()]}


# --------------------------------------------------------------------------- choosing

def upcoming(year: int, month: int, n: int = 5) -> list[dict]:
    """The most followed anime starting that month. Exact dates come straight from AniList."""
    media, _ = anilist.discover(per_page=30, sort=["POPULARITY_DESC"], status_in=["NOT_YET_RELEASED"], format_in=["TV", "ONA"],
                                startDate_greater=year * 10000 + month * 100, startDate_lesser=year * 10000 + month * 100 + 32)
    return [m for m in media if m["startDate"].get("day") and m["title"].get("english") and "Ecchi" not in m["genres"]
            and m.get("trailer") and any(l["type"] == "INFO" for l in m["externalLinks"] or [])][:n]


def plan(db: dict, now: datetime | None = None, room: bool = True, skip: set[str] = frozenset()) -> dict:
    """The one news post that is due now, or why there is none. `room`: news is still under its share of the week (priorities.py).
    `skip`: stories that can't be used in this run."""
    now = now or datetime.now(timezone.utc)
    local, c = now.astimezone(ZONE), settings.current
    if not c["newsOn"]:
        return {"post": None, "why": "news is switched off"}
    done, live = news_posts(db), stories(db)
    today = local.date()
    made = sum(datetime.fromisoformat(p["createdAt"]).astimezone(ZONE).date() == today for p in done.values())
    if made >= c["newsPerDay"]:
        return {"post": None, "why": f"already made {made} news posts today"}
    age = lambda s: (today - date.fromisoformat(s["announced"])).days
    ranked = sorted(((k, s) for k, s in live.items() if k not in skip), key=lambda kv: -kv[1]["score"])
    fresh = [(k, s) for k, s in ranked if age(s) <= FRESH_DAYS and not s.get("posts")]

    recent = {i for p in done.values() if p["type"] == "single" and (now - datetime.fromisoformat(p["createdAt"])).days < 3
              for k in p["stories"] for i in live.get(k, {}).get("franchise") or []}
    for k, s in fresh:
        urgent = s["event"] in ("delay", "cancellation")
        if s["score"] >= BREAKING and (room or (s["score"] >= MAJOR and age(s) <= 1)) and (urgent or not recent & set(s["franchise"])):
            return {"post": {"type": "single", "key": f"single:{k}", "title": s["headline"], "stories": [k]},
                    "why": "major story" if room else "breaking news, ahead of the usual shares"}
    if not room:
        return {"post": None, "why": "news has had its share of this week, and nothing major broke"}
    week = f"weekly:{today.isocalendar().year}-W{today.isocalendar().week:02d}"
    keys = {p["key"] for p in done.values()}
    if c["newsWeekly"] and today.weekday() == 6 and local.hour >= 10 and week not in keys:
        top = [(k, s) for k, s in ranked if age(s) <= KEEP_DAYS and s["status"] == "confirmed"][:7]
        if len(top) >= 4:
            return {"post": {"type": "weekly", "key": week, "title": "The Biggest Anime News This Week",
                             "stories": [k for k, _ in top]}, "why": "weekly recap"}
    nxt = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
    month = f"upcoming:{nxt:%Y-%m}"
    if c["newsUpcoming"] and (nxt - today).days <= 7 and month not in keys:
        return {"post": {"type": "upcoming", "key": month, "title": f"5 Anime Releasing in {MONTHS[nxt.month - 1]}", "stories": [],
                         "year": nxt.year, "month": nxt.month}, "why": "next month's releases"}
    if c["newsDaily"] and local.hour >= 17 and f"daily:{today}" not in keys:
        top = [(k, s) for k, s in fresh if age(s) <= 1 and s["status"] == "confirmed"][:5]
        if len(top) >= 3:
            return {"post": {"type": "daily", "key": f"daily:{today}", "title": f"{len(top)} Anime News Updates for {MONTHS[today.month - 1]} {today.day}",
                             "stories": [k for k, _ in top]}, "why": "daily summary"}
    return {"post": None, "why": "nothing major, and no recap is due"}
