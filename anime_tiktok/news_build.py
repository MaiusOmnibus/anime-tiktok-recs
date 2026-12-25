"""Turns the planned news post into slides, captions and a record the existing bundle, video, Drive and Buffer steps use."""
from __future__ import annotations

import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

from . import anilist, caption as caption_mod, comics, compose, config, drive, \
    http, media as media_mod, news, news_slides as sl, pipeline, screenshots

CREDIT = "Artwork: official key visuals and covers listed on AniList. All rights belong to their owners."
TAGS = {"new-season": "newseason", "adaptation": "animeadaptation", "trailer": "animetrailer", "movie": "animemovie",
        "delay": "animedelay", "upcoming": "upcominganime"}


class NoArt(ValueError):
    """The series has no official picture that is large enough."""


def art_for(entry: dict | None, folder: Path) -> tuple[Image.Image | None, Image.Image | None, list[dict]]:
    """(upright art, wide art, where they came from), only from this series' own AniList entry."""
    if not entry:
        return None, None, []
    used, found = [], {}
    for kind, url in (("official_cover", (entry.get("coverImage") or {}).get("extraLarge")), ("official_banner", entry.get("bannerImage"))):
        if not url or "/default" in url:
            continue
        dest = folder / f"{kind.split('_')[1]}.jpg"
        try:
            http.download(url, dest)
            c = screenshots.analyse(screenshots.Candidate(str(dest), kind, url, None, None, permission=comics.PERMISSION))
        except Exception:
            continue
        img = Image.open(dest).convert("RGB")        # a key visual is shown whole, with its own borders
        if kind == "official_banner":                # very wide, so keep the part with the characters
            img = img.crop(compose.smart_crop_box(img, c.faces))
        if img.width < (400 if kind == "official_cover" else 560):
            continue
        found[kind] = img
        used.append({"file": dest.name, "source_url": url, "source_type": kind, "anilist_id": entry["id"], "permission": comics.PERMISSION})
    if not found.get("official_cover"):
        raise NoArt(f"No usable official art for {entry['title']['romaji']}")
    return found["official_cover"], found.get("official_banner"), used


def news_art(entry: dict | None, folder: Path) -> tuple[Image.Image | None, Image.Image | None, list[dict]]:
    """art_for, or the same from the direct sequel or prequel when the entry's own cover is missing or too small."""
    try:
        return art_for(entry, folder)
    except NoArt as e:
        edges = (entry.get("relations") or {}).get("edges") or []
        for kind in ("SEQUEL", "PREQUEL"):
            for node in (x["node"] for x in edges if x["relationType"] == kind and x["node"]["type"] == entry["type"]):
                other = anilist.get_media(node["id"])
                if not other or other.get("isAdult") or "Ecchi" in (other.get("genres") or []):
                    continue
                shutil.rmtree(folder, ignore_errors=True)       # the files have the same names
                try:
                    return art_for(other, folder)
                except NoArt:
                    continue
        shutil.rmtree(folder, ignore_errors=True)
        raise e


def _credit(s: dict) -> str:
    names = list(dict.fromkeys(x["publisher"] for x in s["sources"]))
    day = datetime.fromisoformat(s["announced"])
    return f"Source: {', '.join(names[:2])}  •  {news.MONTHS[day.month - 1][:3]} {day.day}, {day.year}"


def _chip(s: dict) -> str:
    return "Rumor, not confirmed" if s["status"] == "rumor" else news.EVENTS[s["event"]][0]


def _when(s: dict) -> str:
    text = news.release_text(s.get("release"))
    if not text or text.lower() in s["headline"].lower():      # said once is enough
        return ""
    verb = {"delay": "New date", "return": "Returns", "ending": "Ends", "new-series": "Starts"}.get(s["event"], "Premieres")
    return f"{verb}: {text}"


def _name(entry: dict) -> str:
    return entry["title"].get("english") or entry["title"]["romaji"]


def _caption(title: str, lines: list[str], sources: list[str], question: str, kinds: set[str], tags: list[str]) -> dict:
    base = {"anime": ["#anime", "#animenews", "#animetiktok"], "manga": ["#manga", "#manganews"],
            "manhwa": ["#manhwa", "#webtoon"], "manhua": ["#manhua"]}
    allt = [t for k in media_mod.ALL if k in kinds for t in base[k]] or base["anime"]
    allt += ["#" + re.sub(r"[^a-z0-9]", "", news._core(t.split(":")[0])) for t in tags if t] + ["#fyp"]
    allt = [t for t in dict.fromkeys(allt) if 3 <= len(t) <= 30][:12]
    body = "\n".join([title, "", *lines, "", f"{question} Tell me in the comments ⬇️", "", "Sources: " + ", ".join(sources)])
    general = [t for t in allt if t not in caption_mod.TIKTOK_ONLY]
    return {"caption": body + "\n\n" + " ".join(allt), "hashtags": allt, "instagram": body + "\n\n" + " ".join(general)}


def build(db_path: str | None, now: datetime | None = None, backend: str = "manifest", force: dict | None = None,
          room: bool = True) -> dict:
    now = now or datetime.now(timezone.utc)
    local = config.OUTPUT_DIR / "news" / "db.json"
    db = {**news.load_db(db_path), **news.load_db(str(local))}
    skipped: dict[str, str] = {}                  # stories without usable art; only this run leaves them out
    while True:
        due = {"post": force, "why": "asked for"} if force else news.plan(db, now, room, skip=set(skipped))
        if not due["post"]:
            return {"built": None, "why": due["why"], "skipped": skipped}
        try:
            return {**_build(due, db, now, backend), "skipped": skipped}
        except StoryWithoutArt as e:
            if force:
                raise
            skipped[e.key] = str(e)


class StoryWithoutArt(NoArt):
    def __init__(self, key: str, why: str):
        super().__init__(why)
        self.key = key


def _build(due: dict, db: dict, now: datetime, backend: str) -> dict:
    post = due["post"]
    S = drive.ensure_staging()
    title = post["title"]
    items = [(k, db[k]) for k in post["stories"]]
    if post["type"] == "weekly" and any(s["media"] != "anime" for _, s in items):
        title = "The Biggest Anime and Manga News This Week"
    project = pipeline.project_name(f"News - {title}", now.astimezone(news.ZONE).date())
    done, ready, info = S / "Finished Images" / project, S / "Ready to Post" / project, S / "Anime Information" / project
    shots = S / "Original Screenshots" / project
    slides, art_log, series = [], [], []

    def art(entry, name):
        cover, banner, used = news_art(entry, shots / re.sub(r"\W+", "_", name)[:60])
        art_log.extend({"series": name, **u} for u in used)
        return cover, banner

    def record(path: Path, name: str, entry: dict | None, facts: str, text: str, url: str) -> None:
        slides.append(path)
        series.append({"title": name, "media": media_mod.of(entry).key if entry else "anime", "anilist_id": (entry or {}).get("id"),
                       "year": None, "facts": facts, "genres": [], "synopsis": text, "url": url, "file": path.name})

    # all the art first, so a story without any leaves nothing half made
    arts = {}
    for i, (key, s) in enumerate(items, 1):
        entry = anilist.get_media(s["anilist_id"]) if s["anilist_id"] else None
        try:
            arts[key] = (entry, *art(entry, s["series"] or ("news" if post["type"] == "single" else f"story {i}")))
        except NoArt as e:
            shutil.rmtree(shots, ignore_errors=True)
            raise StoryWithoutArt(key, str(e)) from e
    entries = []
    if post["type"] == "upcoming":
        for m in news.upcoming(post["year"], post["month"], 10):     # most followed first; spares for any without art
            if len(entries) == 5:
                break
            try:
                arts[m["id"]] = art(m, _name(m))
            except NoArt:
                continue
            entries.append(m)
        if len(entries) < 5:
            shutil.rmtree(shots, ignore_errors=True)
            return {"built": None, "why": "fewer than 5 verified releases with official art next month"}
    for d in (done, ready, info):
        d.mkdir(parents=True, exist_ok=True)

    if post["type"] == "single":
        key, s = items[0]
        entry, cover, banner = arts[key]
        slides.append(sl.headline_slide(cover, _chip(s), s["headline"], _when(s), _credit(s), done / "00_Headline.png"))
        label = "What we know"
        p = sl.facts_slide(banner or cover, label, [s["summary"], *s["details"]], _credit(s), done / "01_Facts.png")
        record(p, s["series"] or "What we know", entry, _when(s), s["summary"], s["sources"][0]["url"])
        question = {"trailer": "Are you watching this?", "delay": "Worth the wait?", "cancellation": "Did you see this coming?",
                    "hiatus": "Are you caught up?"}.get(s["event"], "Are you hyped for this?")
        lines = [s["summary"], *s["details"], *([_when(s)] if _when(s) else [])]
        kinds, tags = {s["media"]}, [s["series"], TAGS.get(s["event"], "")]
        last = cover
        sources = list(dict.fromkeys(x["publisher"] for x in s["sources"]))
    elif post["type"] == "upcoming":
        entries.sort(key=lambda m: m["startDate"]["day"])
        covers, lines = [], []
        for i, m in enumerate(entries, 1):
            cover, _ = arts[m["id"]]
            covers.append(cover)
            when = f"Premieres: {news.release_text(m['startDate'])}"
            studio = ", ".join(n["name"] for n in m["studios"]["nodes"][:2])
            text = " • ".join(x for x in (f"Studio: {studio.rstrip('.')}" if studio else "", " / ".join(m["genres"][:3])) if x)
            p = sl.story_slide(cover, f"{i} of {len(entries)}", _name(m), text, when, "Date: AniList, Japan time", done / f"{i:02d}_Release.png")
            record(p, _name(m), m, when, text, m["siteUrl"])
            lines.append(f"{i}. {_name(m)} • {news.release_text(m['startDate'])}")
        slides.insert(0, sl.cover_slide(covers, "Coming soon", title, "Japan dates, which can still change", done / "00_Headline.png"))
        question, kinds, tags, last = "Which one are you watching first?", {"anime"}, [TAGS["upcoming"], *[_name(m) for m in entries]], covers[0]
        sources = ["AniList"]
    else:
        covers, lines = [], []
        for i, (key, s) in enumerate(items, 1):
            entry, cover, _ = arts[key]
            covers.append(cover)
            p = sl.story_slide(cover, _chip(s), s["headline"], s["summary"], _when(s), _credit(s), done / f"{i:02d}_Story.png")
            record(p, s["series"] or s["headline"], entry, _when(s), s["summary"], s["sources"][0]["url"])
            lines.append(f"{i}. {s['headline']}")
        chip = "Weekly recap" if post["type"] == "weekly" else "Daily update"
        slides.insert(0, sl.cover_slide(covers, chip, title, f"{len(items)} confirmed stories", done / "00_Headline.png"))
        question, last = "Which news are you most excited about?", next((c for c in covers if c), None)
        kinds, tags = {s["media"] for _, s in items}, [s["series"] for _, s in items]
        sources = list(dict.fromkeys(x["publisher"] for _, s in items for x in s["sources"]))
    slides.append(sl.sources_slide(last, question, sources, CREDIT if art_log else "", done / "99_Sources.png"))

    for p in slides:
        img = Image.open(p)
        if img.size != (sl.W, sl.H):
            raise RuntimeError(f"{p.name} is {img.size}, not 1080x1920")
        img.convert("RGB").save(ready / f"{p.stem}.jpg", "JPEG", quality=95, subsampling=0, optimize=True)
    cap = _caption(title, lines, sources, question, {k for k in kinds if k in media_mod.ALL}, tags)
    (ready / "caption.txt").write_text(cap["caption"])
    (ready / "instagram.txt").write_text(cap["instagram"])
    (info / "caption.txt").write_text(cap["caption"])
    kind = next(iter(kinds)) if len(kinds) == 1 else "mixed"
    meta = {"type": post["type"], "key": post["key"], "stories": post["stories"],
            "sources": [{k: x[k] for k in ("publisher", "url", "date")} for _, s in items for x in s["sources"]]}
    summary = {"project": project, "topic": title, "mode": "news", "media": kind, "category": f"news-{post['type']}", "question": question,
               "news": meta, "spares": [], "series": series, "images": [str(p) for p in slides], "caption": cap, "art": art_log,
               "evidence": {k: s for k, s in items}}
    (info / "project.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False))
    (shots / "sources.json").parent.mkdir(parents=True, exist_ok=True)
    (shots / "sources.json").write_text(json.dumps(art_log, indent=2, ensure_ascii=False))

    stamp = now.astimezone(timezone.utc).isoformat(timespec="seconds")
    pid = "post-" + re.sub(r"[^a-z0-9]+", "-", post["key"].lower()).strip("-")
    changed = {pid: {**db.get(pid, {}), "kind": "post", "type": post["type"], "key": post["key"], "headline": title, "project": project,
                     "stories": post["stories"], "createdAt": stamp}}
    for k, s in items:
        changed[k] = {**s, "posts": [*s["posts"], pid]}
    files = news.write_records(changed, db)
    news.save_local({**db, **changed})
    if backend == "api":
        summary["drive_link"] = drive.upload_api(project)
    elif backend == "local":
        summary["drive_link"] = str(drive.sync_local(project))
    else:
        drive.write_manifest(project)
    return {"built": project, "why": due["why"], "title": title, "slides": [p.name for p in slides], "caption": cap["caption"],
            "save_after_upload": files}
