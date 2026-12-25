"""Character posts, hidden details, manga vs anime, explainers and similar series (formats.py).

  features plan  --db FILE               what the next automatic post is: a recommendation, or a format with ideas
  features check script.json --db FILE   verifies a researched script
  features build script.json --db FILE   checks it again and makes the post

A script says what each slide shows; the code decides how it looks, adds the labels, and refuses what it can't
verify. Past posts live in the dashboard's `features` collection."""
from __future__ import annotations

import hashlib
import json
import random
import re
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path

from . import anilist, autopilot, categories, config, formats, history, info as info_mod, media as media_mod, news, \
    news_sources as src, settings
from .news import _norm

# Reference works. Two of them must agree, unless an official or news source, or AniList's own text, backs the claim.
REFERENCE = {"fandom.com": "Fandom", "wikipedia.org": "Wikipedia", "wiki.gg": "wiki.gg", "cbr.com": "CBR", "screenrant.com": "Screen Rant",
             "gamerant.com": "Game Rant", "tvtropes.org": "TV Tropes", "myanimelist.net": "MyAnimeList", "anime-planet.com": "Anime-Planet",
             "reactormag.com": "Reactor", "dualshockers.com": "DualShockers", "thegamer.com": "TheGamer"}
LIMITS = {"title": 60, "heading": 48, "text": 230, "side": 110, "rank": 170, "name": 60, "choice": 90}
COUNT = {"points": (3, 7), "versus": (2, 5), "cast": (4, 7), "picks": (5, 5)}
COMMON = set("the and for his her their who how why what with from into first last real best that this was are not all one two new own out".split())
THEORY = r"\btheor(y|ies|ize)|\bfans? (think|believe|speculate|suspect)|\bspeculat|\brumou?r"      # not made here
RANKED = r"\b(rank(ed|ing|s)?|strongest|weakest|best|worst|top \d+|number (one|\d+)|tier list)\b"        # characters aren't ranked
SERIES_GAP, CHARACTER_GAP, FORMAT_GAP = 14, 30, 120     # days
_CHAR = """id name { full native alternative } image { large } description(asHtml: false) favourites
  media(perPage: 25, sort: POPULARITY_DESC) { nodes { id type isAdult countryOfOrigin title { english romaji } } }"""


# --------------------------------------------------------------------------- database

def load_db(path: str | None) -> dict[str, dict]:
    return news.load_db(path)


def posts(db: dict) -> list[dict]:
    return sorted((r for r in db.values() if r.get("kind") == "feature"), key=lambda r: r["createdAt"])


def write_record(rec: dict, extra: dict[str, dict]) -> list[dict]:
    """The files to save on the dashboard: this post's memory, and its line in the History tab."""
    out = config.OUTPUT_DIR / "features"
    out.mkdir(parents=True, exist_ok=True)
    files = []
    for path, doc in {f"features/{rec['id']}": rec, **extra}.items():
        f = out / (path.replace("/", "_") + ".json")
        f.write_text(json.dumps(doc, ensure_ascii=False))
        files.append({"op": "set", "path": path, "file_path": str(f)})
    return files


# --------------------------------------------------------------------------- who and what

def character(cid: int) -> dict | None:
    return anilist.gql(f"query($i:Int){{ Character(id:$i){{ {_CHAR} }} }}", {"i": int(cid)})["Character"]


def cast(media_id: int, n: int = 10) -> list[dict]:
    q = """query($i:Int,$n:Int){ Media(id:$i){ characters(perPage:$n, sort:[FAVOURITES_DESC]){ edges { role node { id name { full } favourites } } } } }"""
    return [{"character_id": e["node"]["id"], "name": e["node"]["name"]["full"], "role": e["role"].lower(), "favourites": e["node"]["favourites"]}
            for e in anilist.gql(q, {"i": media_id, "n": n + 6})["Media"]["characters"]["edges"] if e["role"] != "BACKGROUND"][:n]    # no cameos


def entity(slide: dict) -> tuple[str, dict | None]:
    """('character' | 'series' | 'none', the AniList record)."""
    if slide.get("character_id"):
        return "character", character(slide["character_id"])
    if slide.get("anilist_id"):
        return "series", anilist.get_media(int(slide["anilist_id"]))
    return "none", None


def names(kind: str, rec: dict) -> list[str]:
    n = rec["name"] if kind == "character" else None
    return [x for x in ([n["full"], n.get("native"), *(n.get("alternative") or [])] if n else news._names(rec)) if x]


def display(kind: str, rec: dict) -> str:
    return rec["name"]["full"] if kind == "character" else rec["title"].get("english") or rec["title"]["romaji"]


def _entity_problem(slide: dict, where: str, need: bool) -> tuple[str, dict | None, list[str]]:
    kind, rec = entity(slide)
    if not rec:
        return kind, None, [f"{where}: needs a character_id or anilist_id that exists, for the right picture"] if need or kind != "none" else []
    bad, name = [], slide.get("name") or slide.get("title")
    # "Satoru Gojo" and "Satoru Gojou" are the same person; a longer or shorter form of a name is fine too
    if name and not any(set(_norm(name).split()) <= set(_norm(x).split()) or SequenceMatcher(None, _norm(name), _norm(x)).ratio() > 0.86
                        for x in names(kind, rec)):
        bad.append(f"{where}: AniList {rec['id']} is {display(kind, rec)!r}, not {name!r}")
    adult = rec["media"]["nodes"][:1] and rec["media"]["nodes"][0]["isAdult"] if kind == "character" else \
        rec.get("isAdult") or "Ecchi" in (rec.get("genres") or [])
    if adult:
        bad.append(f"{where}: not suitable for a general audience")
    if kind == "character" and "default" in (rec["image"]["large"] or "default"):
        bad.append(f"{where}: {display(kind, rec)} has no picture")
    return kind, rec, bad


# --------------------------------------------------------------------------- evidence

def _anilist_text(url: str) -> tuple[str, str] | None:
    """(open text, spoiler text) of an AniList page, straight from its API."""
    m = re.search(r"anilist\.co/(character|anime|manga)/(\d+)", url)
    if not m:
        return None
    rec = character(int(m[2])) if m[1] == "character" else anilist.get_media(int(m[2]))
    raw = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", (rec or {}).get("description") or "")
    hidden = " ".join(re.findall(r"~!(.*?)!~", raw, re.S))
    return src.plain(re.sub(r"~!.*?!~", " ", raw, flags=re.S)), src.plain(hidden)


def evidence(sources: list[dict], where: str, links: list[str], spoilers: bool) -> tuple[str, list[dict], list[str], bool]:
    """(quoted words, kept sources, problems, whether that is enough for a fact)."""
    words, kept, bad, strong, refs = [], [], [], False, set()
    for s in sources or []:
        url, quote = s.get("url") or "", " ".join((s.get("quote") or "").split())
        if len(quote) < 20:
            bad.append(f"{where}: a source needs the sentence that supports the slide")
            continue
        if text := _anilist_text(url):
            if _norm(quote) in _norm(text[1]) and not spoilers:
                bad.append(f"{where}: AniList marks that sentence as a spoiler, but the script says it has none")
            if _norm(quote) not in _norm(" ".join(text)):
                bad.append(f"{where}: that sentence isn't in AniList's text")
                continue
            tier, publisher, read, strong = "official", "AniList", True, True
        else:
            tier, publisher = src.classify(url, links)
            if tier == "other":
                publisher = src._lookup(src.host(url), REFERENCE)
                if not publisher:
                    continue
                tier = "reference"
                refs.add(publisher)
            else:
                strong = True
            page = src.page_text(url)
            read = page is not None
            if read and _norm(quote) not in _norm(page):
                bad.append(f"{where}: that sentence isn't on the {publisher} page")
                continue
        words.append(quote)
        kept.append({"url": url, "publisher": publisher, "tier": tier, "quote": quote[:400], "read": read})
    return " ".join(words), kept, bad, strong or len(refs) >= 2


def unsupported(text: str, facts: str) -> list[str]:
    out = [f"the number {n} isn't in any source" for n in sorted(set(re.findall(r"\d+", text)))
           if not re.search(rf"(?<!\d)0*{int(n)}(?!\d)", facts)]
    return out + [f"{m} isn't in any source" for m in news.MONTHS if m != "May" and re.search(rf"\b{m}\b", text)
                  and not re.search(rf"\b{m[:3]}", facts)]


# --------------------------------------------------------------------------- checking a script

def _fields(slide: dict, where: str, **limits) -> list[str]:
    bad = []
    for name, (limit, need) in limits.items():
        v = slide.get(name)
        if v is not None and not isinstance(v, str):
            bad.append(f"{where}: {name} must be text")
        elif need and not (v or "").strip():
            bad.append(f"{where}: needs {name}")
        elif len(v or "") > limit:
            bad.append(f"{where}: {name} is over {limit} characters")
    return bad


SHAPES = {   # what each slide must say: name=(limit, required)
    "points": dict(heading=(LIMITS["heading"], True), text=(LIMITS["text"], True)),
    "versus": dict(heading=(LIMITS["heading"], True), left=(LIMITS["side"], True), right=(LIMITS["side"], True)),
    "cast": dict(name=(LIMITS["name"], True), text=(LIMITS["rank"], True)),
    "picks": dict(title=(120, True), reason=(LIMITS["rank"], True)),
}


def check(script: dict, db: dict, now: datetime | None = None) -> tuple[dict | None, list[str]]:
    """(the verified script, problems). Any problem means it isn't made."""
    now = now or datetime.now(timezone.utc)
    f = formats.FORMATS.get(str(script.get("format") or "").removeprefix("feature:"))
    if not f:
        return None, [f"unknown format {script.get('format')!r}"]
    title, media = " ".join((script.get("title") or "").split()), script.get("media")
    bad = _fields({"title": title}, "post", title=(LIMITS["title"], True)) + _fields(script, "post", hook=(LIMITS["choice"], False))
    if media not in media_mod.KINDS or (media != "mixed" and media not in f.media) or (media == "mixed" and f.media != formats.ANY):
        bad.append(f"media must be one of {', '.join(f.media)}")
    if autopilot.BAD_CHARS.search(title):
        bad.append("the title has a character that can't be used in a file name")
    slides = [dict(s) for s in script.get("slides") or []]
    lo, hi = COUNT[f.shape]
    if not lo <= len(slides) <= hi:
        return None, bad + [f"{f.key} needs {lo} to {hi} slides, not {len(slides)}"]
    if (m := re.search(r"\b(\d{1,2})\b(?! ?Seconds)", title, re.I)) and int(m[1]) != len(slides) \
            and f.shape in ("points", "cast", "picks") and not re.search(rf"(?:season|part|gen)\s*{m[1]}", title, re.I):
        bad.append(f"the title says {m[1]}, but there are {len(slides)} slides")

    # spoilers must be declared, and can't be waved away for formats that live on them
    spoil = " ".join((script.get("spoilers") or "").split())
    if not spoil:
        bad.append('needs "spoilers": what the post spoils, for example "Hunter x Hunter, up to the end of the anime", or "none"')
    elif spoil.lower() == "none" and f.spoil:
        bad.append(f"{f.key} posts always spoil something; say what")
    elif len(spoil) > LIMITS["choice"]:
        bad.append(f"spoilers is over {LIMITS['choice']} characters")
    spoils = spoil.lower() != "none"

    # subjects
    subject, chars, series, links, found = None, [], [], [], []
    if script.get("subject"):
        _, subject, why = _entity_problem({"anilist_id": script["subject"].get("anilist_id"), "name": script["subject"].get("series")}, "subject", True)
        bad += why
        if subject:
            series.append(subject)
            links = [l["url"] for l in subject.get("externalLinks") or [] if l.get("type") == "INFO"]
    elif f.group in ("adaptation", "explained", "details") or f.key in ("read-next", "after-finishing"):
        bad.append("needs a subject series")
    sides = {}
    if f.shape == "versus":
        for side in ("left", "right"):
            kind, rec, why = _entity_problem(script.get(side) or {}, side, True)
            bad += why + _fields(script.get(side) or {}, side, name=(LIMITS["name"], True))
            sides[side] = (kind, rec)
        if all(r for _, r in sides.values()):
            (lk, l), (rk, r) = sides["left"], sides["right"]
            if (lk, l["id"]) == (rk, r["id"]):
                bad.append("both sides are the same")
            if f.key in ("panel-vs-scene", "design-changes", "pacing", "faithful"):
                if not (lk == rk == "series" and l["type"] == "MANGA" and r["type"] == "ANIME"):
                    bad.append("left must be the comic's AniList entry and right the anime's")
                elif not info_mod.franchise_ids(l) & info_mod.franchise_ids(r):
                    bad.append("those two aren't the same story")
    kept_all, used = [], set()
    for i, s in enumerate(slides, 1):
        where = f"slide {i}"
        s["sources"] = s.get("sources") or []
        bad += _fields(s, where, **SHAPES[f.shape])
        kind, rec, why = ("none", None, []) if f.shape == "picks" else _entity_problem(s, where, f.shape == "cast")
        bad += why
        found.append((kind, rec))
        if rec:
            if (kind, rec["id"]) in used and f.shape not in ("points", "versus"):
                bad.append(f"{where}: {display(kind, rec)} appears twice")
            used.add((kind, rec["id"]))
            (chars if kind == "character" else series).append(rec)
            if kind == "character" and subject:
                fam = info_mod.franchise_ids(subject)
                if not fam & {n["id"] for n in rec["media"]["nodes"]}:
                    bad.append(f"{where}: {display(kind, rec)} isn't in {display('series', subject)}")
        ours = " ".join(str(s.get(k) or "") for k in ("heading", "text", "left", "right", "reason"))
        words, kept, why, enough = evidence(s["sources"], where, links, spoils)
        bad += why
        s["sources"] = kept
        kept_all += kept
        facts = " ".join([words, *(names(kind, rec) if rec else []), *(news._names(subject) if subject else [])])
        if f.stance == "fact" and not enough:
            bad.append(f"{where}: a fact needs AniList's own text, one official or news source, or two reference sites")
        if f.stance == "fact" and words:
            key = {w for w in re.findall(r"[^\W\d_]{3,}", _norm(f"{s.get('heading', '')} {display(kind, rec) if rec else ''} {display('series', subject) if subject else ''}"))}
            key -= COMMON
            said = _norm(words).split()
            for x in kept:               # a sentence from someone's own AniList page is about them, even when it says "he"
                if m := re.search(r"anilist\.co/character/(\d+)", x["url"]):
                    said += _norm(character(int(m[1]))["name"]["full"]).split()
            stem = lambda w: w[:5]       # "generations" and "Generation"
            if key and not {stem(k) for k in key} & {stem(w) for w in said}:
                bad.append(f"{where}: the quoted sentence is about something else")
        if re.search(THEORY, ours, re.I):
            bad.append(f"{where}: theories and speculation aren't used")
        if f.shape == "cast":
            if kind == "series":
                bad.append(f"{where}: needs a character")
            if re.search(RANKED, ours, re.I):
                bad.append(f"{where}: characters aren't ranked; say what makes this one good")
        bad += [f"{where}: {w}" for w in unsupported(ours, facts)]
        if re.search(news.BAIT, ours, re.I):
            bad.append(f"{where}: clickbait wording")
    if re.search(THEORY, f"{title} {script.get('hook') or ''}", re.I):
        bad.append("theories and speculation aren't used")
    if f.shape == "cast" and re.search(RANKED, f"{title} {script.get('hook') or ''}", re.I):
        bad.append("the title ranks characters")
    if re.search(news.BAIT, title, re.I):
        bad.append("clickbait title")
    if f.group == "character" and f.shape == "points" and not any(k == "character" for k, _ in found):
        bad.append("needs the character_id of who the post is about, on at least one slide")
    picks = []
    if f.shape == "picks":
        picks, why = _check_picks(slides, media, subject)
        bad += why
    for kind, rec in sides.values():
        if rec:
            (chars if kind == "character" else series).append(rec)

    checked = {"format": f.key, "group": f.group, "shape": f.shape, "stance": f.stance, "title": title, "media": media, "hook": script.get("hook") or "",
               "spoilers": spoil if spoils else "", "subject": subject, "left": script.get("left"), "right": script.get("right"),
               "sides": sides, "slides": slides, "found": found, "picks": picks,
               "characters": list(dict.fromkeys(c["id"] for c in chars)), "sources": kept_all,
               "series": sorted({i for m in ([subject] if subject else [r for _, r in sides.values() if r and "type" in r]) for i in info_mod.franchise_ids(m)}),
               "seriesNames": list(dict.fromkeys(display("series", m) for m in series)) or
               list(dict.fromkeys((n["title"]["english"] or n["title"]["romaji"]) for c in chars for n in c["media"]["nodes"][:1]))}
    bad += repeats(checked, db, now)
    return checked, list(dict.fromkeys(bad))


def _check_picks(slides: list[dict], media: str, subject: dict | None) -> tuple[list[dict], list[str]]:
    """The recommendation system's own checks: verified entry, official art, never recommended before."""
    cat = categories.Category("feature-picks", [], research=True, min_score=68)
    exclude = history.used_ids() | (info_mod.franchise_ids(subject) if subject else set())
    out, bad = [], []
    for i, s in enumerate(slides, 1):
        entry, why = autopilot.check_pick({**s, "sources": [x["url"] for x in s["sources"]]}, cat,
                                          exclude | {x for m in out for x in info_mod.franchise_ids(m)}, media)
        if why:
            bad.append(f"slide {i}: {s.get('title')}: {why}")
        else:
            out.append(entry)
    if len(out) == len(slides) and sum(autopilot._tier(m) != "popular" for m in out) < 2:
        bad.append("at least two picks must be lesser known")
    return out, bad


def repeats(c: dict, db: dict, now: datetime) -> list[str]:
    bad, main = [], set(c["series"])
    solo = c["group"] == "character" and c["shape"] == "points"
    for p in posts(db):
        days = (now - datetime.fromisoformat(p["createdAt"])).days
        if SequenceMatcher(None, _norm(p["title"]), _norm(c["title"])).ratio() > 0.86 and days < 365:
            bad.append(f"too close to a past title: {p['title']!r}")
        if main & set(p["series"]):
            if days < SERIES_GAP:
                bad.append(f"this series had a post {days} days ago: {p['title']!r}")
            elif p["format"] == c["format"] and days < FORMAT_GAP and (not solo or set(p["characters"]) & set(c["characters"])):
                bad.append(f"this series already had a {c['format']} post: {p['title']!r}")
        shared = set(p["characters"]) & set(c["characters"])
        if days < CHARACTER_GAP and len(c["characters"]) > 2 and len(shared) * 2 > len(c["characters"]):
            bad.append(f"most of these characters were in {p['title']!r}")
        elif days < CHARACTER_GAP and shared and len(c["characters"]) <= 2:
            bad.append(f"that character was in {p['title']!r}")
    return bad


# --------------------------------------------------------------------------- choosing what comes next

def _off(f: formats.Format) -> bool:
    return f.category in settings.current["disabledCategories"]


def plan(db: dict, want: str | None = None, media: str | None = None, now: datetime | None = None, ideas: bool = True) -> dict:
    now, cfg, past = now or datetime.now(timezone.utc), settings.current, posts(db)
    rng = random.Random(f"{now.date()}/{len(past)}")
    if not want:
        if not cfg["featuresOn"]:
            return {"make": "recommendation", "why": "the other formats are switched off"}
        # keep the chosen share over recent automatic posts, counted from when the formats started
        start = past[0]["createdAt"][:10] if past else now.date().isoformat()
        recs = len({e["project"] for e in history.load() if e["date"] >= start and not str(e.get("category", "")).startswith("feature:")})
        auto = [p for p in past if not p.get("requested")]
        if len(auto) >= cfg["featureShare"] / 100 * (len(auto) + recs + 1):
            return {"make": "recommendation", "why": f"{len(auto)} of {len(auto) + recs} recent posts used the other formats"}
    if want:
        f = formats.FORMATS.get(want.removeprefix("feature:"))
        if not f:
            raise ValueError(f"unknown format {want!r}")
    else:
        open_ = [x for x in formats.FORMATS.values() if not _off(x) and (not media or media == "mixed" or media in x.media)]
        if not open_:
            return {"make": "recommendation", "why": "every other format is switched off"}
        last_g = {p["group"]: i for i, p in enumerate(past)}
        last_f = {p["format"]: i for i, p in enumerate(past)}
        group = min({x.group for x in open_}, key=lambda g: (last_g.get(g, -1), rng.random()))
        f = min((x for x in open_ if x.group == group), key=lambda x: (last_f.get(x.key, -1), rng.random()))
    if not media:
        done = [p["media"] for p in past if p["media"] != "mixed"][-24:]
        total = sum(v for k, v in cfg["mix"].items() if k in f.media) or 1
        options = [k for k in f.media if cfg["mix"].get(k) and (not done or k != done[-1])] or list(f.media)
        media = max(options, key=lambda k: (round(cfg["mix"].get(k, 0) / total * (len(done) + 1) - done.count(k), 6), rng.random()))
    n = len(past)
    tier, era = ("popular", "underrated", "trending")[n % 3], ("new-gen", "any", "old-gen")[(n + n // 3) % 3]       # all nine mixes in turn
    out = {"make": "feature", "format": f.key, "category": f.category, "group": f.group, "shape": f.shape, "stance": f.stance, "media": media,
           "guide": f.guide, "example_title": f.example, "slides": COUNT[f.shape], "must_declare_spoilers": f.spoil, "angle": {"reach": tier, "era": era},
           "recent_posts": [p["title"] for p in past[-15:]], "recent_series": sorted({s for p in past[-15:] for s in p["seriesNames"]})}
    if ideas:
        out["ideas"] = subjects(media, tier, era, past, now, rng)
        if f.shape == "picks":
            out["already_recommended"] = sorted({e["title"] for e in history.load()})
    return out


def subjects(media: str, tier: str, era: str, past: list[dict], now: datetime, rng: random.Random, n: int = 8) -> list[dict]:
    """Series that fit the angle and haven't been used lately, each with its best known characters."""
    kind = media_mod.ALL.get(media, media_mod.ANIME)
    lately = {i for p in past if (now - datetime.fromisoformat(p["createdAt"])).days < 60 for i in p["series"]}
    q: dict = {**kind.filters(), "averageScore_greater": 72 + kind.score_shift, "sort": ["TRENDING_DESC" if tier == "trending" else "POPULARITY_DESC"]}
    if tier == "underrated":
        q |= {"popularity_greater": kind.floor, "popularity_lesser": kind.known, "sort": ["SCORE_DESC"]}
    if era == "old-gen":
        q["startDate_lesser"] = 20100101 if kind.key in ("anime", "manga") else 20170101
    if era == "new-gen":
        q["startDate_greater"] = 20150000
    found = []
    for page in (1, 2):
        for m in anilist.discover(page=page, **q)[0]:
            if not m.get("isAdult") and "Ecchi" not in m["genres"] and not info_mod.is_sequel(m) and not info_mod.franchise_ids(m) & lately:
                found.append(m)
    head = found[:24]
    rng.shuffle(head)
    return [{"series": display("series", m), "anilist_id": m["id"], "year": m["startDate"]["year"], "popularity": m["popularity"],
             "genres": m["genres"][:4], "has_stills": len(m.get("streamingEpisodes") or []) >= 10,
             "characters": cast(m["id"])} for m in head[:n]]


def check_file(path: str, db_path: str | None) -> dict:
    checked, bad = check(json.loads(Path(path).read_text()), load_db(db_path))
    return {"ok": not bad, "problems": bad, "title": (checked or {}).get("title")}


def record(c: dict, project: str, now: datetime, cover: str, requested: bool) -> dict:
    key = hashlib.sha1(project.encode()).hexdigest()[:6]
    return {"kind": "feature", "id": f"{now.date()}-{key}", "format": c["format"], "group": c["group"], "media": c["media"], "title": c["title"],
            "stance": c["stance"], "series": c["series"], "seriesNames": c["seriesNames"][:12], "characters": c["characters"], "cover": cover,
            "project": project, "requested": requested, "createdAt": now.isoformat(timespec="seconds"),
            "sources": [{k: s[k] for k in ("publisher", "url")} for s in c["sources"]]}
