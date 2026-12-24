"""Chooses the day's category, title and anime without any input.

The rotation is worked out from data/history.json alone, so there is no extra
state to store: each history entry records the category it was used for.

  plan()  what to post next, with a shortlist and what still needs research
  run()   builds the post, moving on to another category if one can't be filled
"""
from __future__ import annotations

import json
import random
import re
import shutil
from collections import Counter
from dataclasses import replace
from datetime import date
from pathlib import Path

from . import anilist, categories, config, drive, history, info as info_mod, pipeline, topic as topic_mod
from .categories import Category, release_year

COUNT = 5
SPECIAL_EVERY = 5      # every 5th post is a themed or trend post
OLDEST_CHOICES = 5     # pick at random among this many longest-unused categories
MAX_TITLE = 52         # longer headings do not fit the width of the video
BAD_CHARS = re.compile(r'[\\/:*?"<>|#]')   # a folder can't hold these, and the video heading is the folder name
MAX_TRIES = 6
POPULAR, KNOWN = 150_000, 40_000     # AniList users who list it
# One trending show, then alternating well-known and lesser-known ones.
MIX = ["trending", "known", "popular", "obscure", "known"]

# AniList tags that make sense as "Best <tag> Anime".
TREND_TAG_GROUPS = ("Theme-", "Setting-", "Cast-Traits")
TREND_SKIP = {
    "Isekai", "Revenge", "Super Power", "Achronological Order", "Anachronism", "Time Skip", "Foreign", "Urban",
    "Rural", "Work", "Coastal", "Outdoor Activities", "Heterosexual", "Ero Guro", "Psychosexual", "Nudity", "Incest",
    "Inseki", "Slavery", "Suicide", "Torture", "Drugs", "Age Gap", "Age Regression", "Body Image", "Brainwashing",
    "Blackmail", "Cannibalism", "Terrorism", "Pregnancy", "Disability", "Homeless", "Poverty", "Bullying", "Gore",
    "Cheating", "Teens' Love", "Oiran", "Femboy", "Succubus", "Matriarchy", "Religion", "Pandemic", "Lost Civilization",
    "Tanned Skin", "Language Barrier", "Indigenous Cultures", "Rehabilitation", "Class Struggle", "Chibi", "Orphan",
    "Alternate Universe", "Tragedy", "Iyashikei", "Found Family", "Post-Apocalyptic", "Death Game", "Time Loop",
    "Dissociative Identities", "Female Harem", "Male Harem", "Mixed Gender Harem", "Polyamorous", "Interspecies",
    "Kingdom Management", "Fake Relationship", "Middle East", "Meta", "Crossover", "Educational", "Rescue",
}

TREND_NAMES = {"Royal Affairs": "Royal Court", "Video Games": "Gaming", "Virtual World": "VR World",
               "Cute Girls Doing Cute Things": "Cute Girls", "Cute Boys Doing Cute Things": "Cute Boys",
               "LGBTQ+ Themes": "LGBTQ+", "Medicine": "Medical", "Travel": "Journey", "Politics": "Political",
               "Philosophy": "Philosophical", "Creature Taming": "Monster Taming", "Artificial Intelligence": "AI"}


# --------------------------------------------------------------------------- history

def past_posts() -> list[dict]:
    """One record per past post, oldest first."""
    posts: dict[str, dict] = {}
    for e in history.load():
        key = e.get("category") or ("isekai" if "isekai" in e["topic"].lower() else
                                    "underrated" if "underrated" in e["topic"].lower() else "other")
        posts.setdefault(e["project"], {"category": key, "topic": e["topic"], "variant": e.get("variant")})
    return list(posts.values())


def _kind(key: str) -> str:
    if key in categories.ALL:
        return categories.ALL[key].kind
    return key.split(":")[0] if ":" in key else "core"


def _rng(posts: list[dict]) -> random.Random:
    return random.Random(f"{date.today().isoformat()}/{len(posts)}")


# --------------------------------------------------------------------------- choosing the category

def trending(pages: int = 2) -> list[dict]:
    out = []
    for p in range(1, pages + 1):
        out += anilist.discover(page=p, sort=["TRENDING_DESC"])[0]
    return out


def trend_categories(used: set[str]) -> list[Category]:
    """New categories: tags far more common among trending anime than among
    the most popular anime of all time."""
    allowed = {t["name"] for t in anilist.tag_collection() if not t["isAdult"]
               and (t["category"] or "").startswith(TREND_TAG_GROUPS) and t["name"] not in TREND_SKIP}

    def share(media):
        c = Counter(t["name"] for m in media for t in m.get("tags") or []
                    if t["name"] in allowed and (t.get("rank") or 0) >= 75)
        return c, max(len(media), 1)

    now, n_now = share(trending())
    base, n_base = share([m for p in (1, 2) for m in anilist.discover(page=p, sort=["POPULARITY_DESC"])[0]])
    lift = {t: (c / n_now) / ((base[t] + 2) / n_base) for t, c in now.items() if c >= 4}
    return [Category(f"trend:{t}", ["{n} Best " + name + " Anime", "{n} " + name + " Anime Worth Your Time"], kind="trend",
                     tags=[t], tag_rank=80, group=f"trend:{t}", hashtags=[name + "anime"])
            for t in sorted(lift, key=lambda t: (-lift[t], t)) if f"trend:{t}" not in used
            for name in [TREND_NAMES.get(t, t)]]


def queue(posts: list[dict], rng: random.Random) -> list[Category]:
    """Every category in the order it should be tried today."""
    last = {p["category"]: i for i, p in enumerate(posts)}

    def oldest_first(cats: list[Category]) -> list[Category]:
        left, out = sorted(cats, key=lambda c: (last.get(c.key, -1), rng.random())), []
        while left:
            never = [c for c in left if c.key not in last]
            out.append(left.pop(rng.randrange(len(never) or min(OLDEST_CHOICES, len(left)))))
        return out

    core, special = oldest_first(categories.CORE), []
    since = next((i for i, p in enumerate(reversed(posts)) if _kind(p["category"]) in ("theme", "trend")), len(posts))
    if since >= SPECIAL_EVERY - 1:
        themes, trends = oldest_first(categories.THEMES), trend_categories(set(last))[:3]
        kinds = [_kind(p["category"]) for p in posts]
        prev = next((k for k in reversed(kinds) if k in ("theme", "trend")), "trend")
        special = trends + themes[:2] if prev == "theme" else themes[:2] + trends
    order = special + core
    if posts:
        prev_cat = categories.ALL.get(posts[-1]["category"])
        if prev_cat:  # keep two similar posts apart
            order.sort(key=lambda c: c.group == prev_cat.group)
    return order


def specialise(cat: Category, posts: list[dict], rng: random.Random) -> tuple[Category, dict]:
    """Fills in the moving parts: which year, or which anime to compare with."""
    today = date.today()
    used = {p["variant"] for p in posts if p["category"] == cat.key}
    if cat.year_to and cat.year_to < 0:
        cat = replace(cat, year_to=today.year + cat.year_to)
    if cat.special == "year":
        newest = today.year if today.month == 12 else today.year - 1
        years = [y for y in range(2004, newest + 1) if str(y) not in used] or [newest]
        y = rng.choice(years)
        return replace(cat, year_from=y, year_to=y, hashtags=[f"anime{y}"]), {"year": y, "variant": str(y)}
    if cat.special == "similar":
        seeds = trending() + anilist.discover(sort=["POPULARITY_DESC"])[0]
        ok = {m["id"]: m for m in seeds if (m.get("popularity") or 0) >= POPULAR and (m.get("averageScore") or 0) >= 75
              and str(m["id"]) not in used and not info_mod.is_sequel(m) and m["title"].get("english")
              and len(m["title"]["english"]) <= 28 and not BAD_CHARS.search(m["title"]["english"])}
        if ok:
            seed = rng.choice(list(ok.values())[:15])
            return cat, {"seed": seed["title"]["english"], "variant": str(seed["id"]), "seed_id": seed["id"]}
    return cat, {}


# --------------------------------------------------------------------------- choosing the anime

def _tier(m: dict) -> str:
    p = m.get("popularity") or 0
    return "popular" if p >= POPULAR else "known" if p >= KNOWN else "obscure"


def _similar(cat: Category, seed_id: int, exclude: set[int]) -> dict[str, list[dict]]:
    seed = anilist.get_media(seed_id)
    exclude = exclude | info_mod.franchise_ids(seed)
    pool = {"popular": [], "known": [], "obscure": []}
    for m in anilist.recommendations(seed_id, min_rating=10):   # 10+ community votes for the pairing
        if m["id"] not in exclude and not cat.misfit(m) and topic_mod.usable(m):
            pool[_tier(m)].append(m)
    return pool


def _search(cat: Category, exclude: set[int], want: int) -> dict[str, list[dict]]:
    base: dict = {"averageScore_greater": cat.min_score - 1}
    if cat.genres:
        base["genre_in"] = cat.genres
    if cat.year_from:
        base["startDate_greater"] = (cat.year_from - 1) * 10000 + 1200   # winter seasons can start in December
    if cat.year_to:
        base["startDate_lesser"] = (cat.year_to + 1) * 10000
    tiers = {"trending": (cat.pop_min, cat.pop_max), "popular": (POPULAR, cat.pop_max),
             "known": (KNOWN, min(POPULAR, cat.pop_max or POPULAR)), "obscure": (cat.pop_min, min(KNOWN, cat.pop_max or KNOWN))}
    pool: dict[str, list[dict]] = {}
    for tier, (lo, hi) in tiers.items():
        pool[tier] = []
        if hi and hi <= lo:
            continue
        # AniList's tag_in means "has all of these", so tags are searched one at a time
        steps = [(page, tag) for page in range(1, 9) for tag in cat.tags or [None]]
        done: set[str | None] = set()
        for page, tag in steps[:2 if tier == "trending" else 8]:
            if tag in done:
                continue
            by_tag = {"tag_in": [tag], "minimumTagRank": cat.tag_rank} if tag else {}
            media, more = anilist.discover(page=page, sort=["TRENDING_DESC" if tier == "trending" else "SCORE_DESC"],
                                           popularity_greater=lo - 1, popularity_lesser=hi, **by_tag, **base)
            pool[tier] += [m for m in media if m["id"] not in exclude and not cat.misfit(m) and topic_mod.usable(m)]
            if not more:
                done.add(tag)
            if len(pool[tier]) >= want:
                break
    return pool


def candidates(cat: Category, extra: dict, exclude: set[int], first: list[dict] = ()) -> list[dict]:
    """Eligible anime in the order to use them: researched picks, then a mix of
    trending, well-known and lesser-known shows. One per franchise."""
    if cat.special == "similar":
        pool = _similar(cat, extra["seed_id"], exclude) if extra.get("seed_id") else {}
    else:
        pool = _search(cat, exclude, want=COUNT + 1)
    order, tiers = list(first), {k: list(v) for k, v in pool.items()}
    while any(tiers.values()):
        for t in MIX:
            if tiers.get(t):
                order.append(tiers[t].pop(0))
    out, seen = [], set(exclude)
    for m in order:
        fam = info_mod.franchise_ids(m)
        if fam & seen:
            continue
        seen |= fam
        out.append(m)
    return out


# --------------------------------------------------------------------------- researched picks

def _norm(s: str) -> str:
    return re.sub(r"[\W_]+", "", s or "").lower()


def check_pick(pick: dict, cat: Category, exclude: set[int]) -> tuple[dict | None, str]:
    """Looks a researched pick up on AniList and verifies it. (media, reason if refused)"""
    name = pick.get("title") or ""
    media = info_mod.resolve(pick.get("anilist_id") or name)
    if not media:
        return None, "not found on AniList"
    names = [t for t in media["title"].values() if t] + (media.get("synonyms") or [])
    if _norm(name) not in {_norm(n) for n in names}:
        return None, f"AniList returned a different title: {names[0]}"
    if pick.get("year") and pick["year"] != release_year(media):
        return None, f"AniList says it was released in {release_year(media)}, not {pick['year']}"
    links = {u for u in pick.get("sources") or [] if re.match(r"https?://\S+\.\S+", u)}
    if (cat.research or cat.open_source) and (len(links) < 2 or not pick.get("reason")):
        return None, "needs a reason and 2 different source links"
    if media.get("isAdult") or media["id"] in exclude or info_mod.franchise_ids(media) & exclude:
        return None, "already used" if not media.get("isAdult") else "adult title"
    why = cat.misfit(media, researched=True)
    if why:
        return None, why
    if not topic_mod.usable(media):
        return None, "a sequel, too short, or not enough official screenshots"
    return media, ""


def load_research(path: str | None) -> dict:
    return json.loads(Path(path).read_text()) if path else {}


def research_category(res: dict) -> Category | None:
    """The category a research file is for. "theme:<slug>" is a new theme."""
    key = res.get("category") or ""
    if key in categories.ALL:
        return categories.ALL[key]
    if key.startswith("trend:"):
        return next((c for c in trend_categories(set()) if c.key == key), None)
    if re.fullmatch(r"theme:[a-z0-9-]+", key) and res.get("title"):
        return Category(key, [], kind="theme", research=True, group=key)
    return None


# --------------------------------------------------------------------------- titles

def make_title(cat: Category, extra: dict, posts: list[dict], rng: random.Random, custom: str | None = None) -> str:
    used = {p["topic"].lower() for p in posts}
    if custom:
        custom = " ".join(custom.split())
        ok = len(custom) <= MAX_TITLE and re.search(rf"\b{COUNT}\b", custom) and custom.lower() not in used \
            and not BAD_CHARS.search(custom)
        if ok:
            return custom
        pipeline.log(f"! Title not used ({MAX_TITLE} characters at most, must contain {COUNT}, must be new): {custom}")
    options = [t.format(n=COUNT, **{"year": "", "seed": "", **extra}) for t in cat.titles]
    options = [o for o in options if len(o) <= MAX_TITLE] or options
    fresh = [o for o in options if o.lower() not in used]
    return rng.choice(fresh or options) if options else ""


# --------------------------------------------------------------------------- commands

def _evidence(m: dict) -> dict:
    return {"anilist_id": m["id"], "title": m["title"].get("english") or m["title"]["romaji"], "year": release_year(m),
            "genres": m.get("genres"), "score": m.get("averageScore"), "popularity": m.get("popularity"),
            "tier": _tier(m), "tags": [f"{t['name']} {t['rank']}" for t in (m.get("tags") or [])[:6]]}


def plan(category: str | None = None) -> dict:
    posts = past_posts()
    rng = _rng(posts)
    exclude = history.used_ids()
    order = [categories.ALL[category]] if category else queue(posts, rng)
    skipped = []
    for cat in order[:MAX_TRIES]:
        cat, extra = specialise(cat, posts, rng)
        pool = candidates(cat, extra, exclude)
        if len(pool) < COUNT:
            skipped.append(f"{cat.key}: only {len(pool)} eligible anime")
            continue
        out = {
            "category": cat.key, "kind": cat.kind, "needs_research": cat.research, "guide": cat.guide,
            "variant": extra, "suggested_title": make_title(cat, extra, posts, rng),
            "shortlist": [_evidence(m) for m in pool[:20]],
            "trending_now": [m["title"].get("english") or m["title"]["romaji"] for m in trending(1)[:20]],
            "recent_posts": [p["topic"] for p in posts[-10:]], "skipped": skipped,
        }
        config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        (config.OUTPUT_DIR / "plan.json").write_text(json.dumps(out, indent=2, ensure_ascii=False))
        return out
    raise RuntimeError("No category has enough unused anime. " + "; ".join(skipped))


def _discard(project: str) -> None:
    for sub in config.DRIVE_SUBFOLDERS:
        shutil.rmtree(drive.STAGING_ROOT / sub / project, ignore_errors=True)


def _build(cat: Category, extra: dict, title: str, first: list[dict], exclude: set[int], backend: str) -> dict | None:
    project = pipeline.project_name(title)
    if (drive.STAGING_ROOT / "Ready to Post" / project).exists():
        raise RuntimeError(f"{project} was already built today")
    pipeline.log(f"\nCategory: {cat.key}\nProject: {project}")
    # a research category has no proof for anything but the researched picks
    pool = first if cat.research else candidates(cat, extra, exclude, first)
    preferred = topic_mod.TopicQuery(raw=title, genres=cat.genres, tags=cat.tags).preferred_genres
    results = []
    for media in pool[:COUNT * 4]:
        if len(results) == COUNT:
            break
        r = pipeline.make_one(media, project, rank=len(results) + 1, preferred_genres=preferred)
        if r and any("differs" in w for w in r["info"].warnings):
            pipeline.log("    ✗ the two databases disagree about it - skipped")
            _drop(r, project)
            r = None
        if r:
            results.append(r)
    if len(results) < COUNT:
        pipeline.log(f"! Only {len(results)} of {COUNT} anime worked for {cat.key}; trying another category.")
        _discard(project)
        return None
    meta = {"category": cat.key}
    if extra.get("variant"):
        meta["variant"] = extra["variant"]
    return pipeline.finish(project, title, "best", [], results, backend, hook=title, hashtags=cat.hashtags, meta=meta)


def _drop(r: dict, project: str) -> None:
    slug = info_mod.slug(r["info"].display_title)
    r["image"].unlink(missing_ok=True)
    (drive.STAGING_ROOT / "Anime Information" / project / f"{slug}.json").unlink(missing_ok=True)
    shutil.rmtree(drive.STAGING_ROOT / "Original Screenshots" / project / slug, ignore_errors=True)


def run(research: str | None = None, category: str | None = None, backend: str = "manifest") -> dict:
    posts = past_posts()
    rng = _rng(posts)
    exclude = history.used_ids()
    res = load_research(research)
    chosen = research_category(res) if res else None
    if res and not chosen:
        pipeline.log(f"! Research file ignored: unknown category {res.get('category')!r}")
    order = queue(posts, rng)
    if category:
        order = [categories.ALL[category]]
    elif chosen:
        order = [chosen] + [c for c in order if c.key != chosen.key]
    for cat in order[:MAX_TRIES * 2]:
        mine = bool(chosen) and cat.key == chosen.key
        if cat.research and not mine:
            continue
        cat, extra = specialise(cat, posts, rng)
        if mine and res.get("variant"):       # keep the year or anime the research was done for
            extra = res["variant"]
            if cat.special == "year":
                cat = replace(cat, year_from=extra["year"], year_to=extra["year"], hashtags=[f"anime{extra['year']}"])
        if cat.special and not extra:
            continue
        first = []
        for pick in (res.get("picks") or []) if mine else []:
            media, why = check_pick(pick, cat, exclude | {i for m in first for i in info_mod.franchise_ids(m)})
            pipeline.log(f"  {'✓' if media else '✗'} {pick.get('title')}{': ' + why if why else ''}")
            if media:
                first.append(media)
        title = make_title(cat, extra, posts, rng, res.get("title") if mine else None)
        done = _build(cat, extra, title, first, exclude, backend)
        if done:
            if mine:
                info_dir = drive.STAGING_ROOT / "Anime Information" / done["project"]
                (info_dir / "research.json").write_text(json.dumps(res, indent=2, ensure_ascii=False))
                if backend == "manifest":
                    drive.write_manifest(done["project"])
            return {**done, "category": cat.key}
    raise RuntimeError("No category could be filled with 5 verified anime.")
