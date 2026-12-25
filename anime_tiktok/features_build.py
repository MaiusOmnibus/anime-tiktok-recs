"""Turns a checked script into slides, captions and the record the existing video, bundle, Drive and Buffer steps use."""
from __future__ import annotations

import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

from . import bundle, caption as caption_mod, comics, drive, feature_slides as fs, features, formats, history, http, info as info_mod, \
    media as media_mod, news, news_build, pipeline, screenshots, priorities
from .news_slides import H, W

FOOT = {"opinion": "Opinion, not fact"}


class Art:
    """Pictures for one post, each from AniList's own entry for that character or series, with a log of where from."""

    def __init__(self, folder: Path):
        self.folder, self.log, self._memo = folder, [], {}

    def character(self, rec: dict) -> Image.Image:
        key = f"character_{rec['id']}"
        if key not in self._memo:
            url = rec["image"]["large"]
            path = http.download(url, self.folder / f"{key}.jpg")
            self._memo[key] = Image.open(path).convert("RGB")
            self.log.append({"file": path.name, "source_url": url, "source_type": "character_portrait", "subject": rec["name"]["full"],
                             "permission": comics.PERMISSION.replace("cover or banner art of this series", "portrait of this character")})
        return self._memo[key]

    def cover(self, entry: dict) -> Image.Image:
        return self._series(entry)[0]

    def banner(self, entry: dict) -> Image.Image | None:
        return self._series(entry)[1]

    def _series(self, entry: dict):
        key = f"series_{entry['id']}"
        if key not in self._memo:
            cover, banner, used = news_build.art_for(entry, self.folder / key)
            self.log += [{**u, "file": f"{key}/{u['file']}", "subject": features.display("series", entry)} for u in used]
            self._memo[key] = (cover, banner)
        return self._memo[key]

    def stills(self, entry: dict, n: int = 6) -> list[Image.Image]:
        """Official episode stills, best first, never from the last quarter of the series."""
        key = f"stills_{entry['id']}"
        if key not in self._memo:
            out = []
            if entry.get("type") == "ANIME" and entry.get("streamingEpisodes"):
                total = info_mod.released_episodes(entry) or 0
                found = screenshots.gather(entry, self.folder / key, total)
                best, everything = screenshots.select_best(found, total) if len(found) >= 2 else ([], [])
                rest = sorted((c for c in everything if not c.rejected and c not in best), key=lambda c: -c.score)
                for c in [*best, *rest][:10]:
                    out.append(screenshots.load_content(c).convert("RGB"))
                    self.log.append({"file": f"{key}/{Path(c.path).name}", "source_url": c.source_url, "source_type": c.source,
                                     "subject": features.display("series", entry), "episode": c.episode, "permission": c.permission})
            self._memo[key] = out
        return self._memo[key][:n]

    def of(self, kind: str, rec: dict | None) -> Image.Image | None:
        return None if not rec else self.character(rec) if kind == "character" else self.cover(rec)

    def pool(self, entry: dict | None) -> list[Image.Image]:
        """Different pictures of one series, for slides without their own subject."""
        if not entry:
            return []
        return [x for x in [*self.stills(entry), self.banner(entry), self.cover(entry)] if x is not None]


def _short(name: str) -> str:
    """A series name that fits a caption tag or a small label."""
    return re.split(r":| - ", name)[0].strip()


def build(script: dict, db: dict, now: datetime | None = None, backend: str = "manifest", requested: bool = False) -> dict:
    now = now or datetime.now(timezone.utc)
    c, bad = features.check(script, db, now)
    if bad:
        return {"built": None, "problems": bad}
    f = formats.FORMATS[c["format"]]
    S = drive.ensure_staging()
    project = pipeline.project_name(c["title"], now.date())
    done, ready, info = S / "Finished Images" / project, S / "Ready to Post" / project, S / "Anime Information" / project
    if (ready / "caption.txt").exists():
        return {"built": None, "problems": [f"{project} was already built"]}
    shots = S / "Original Screenshots" / project
    try:
        return _make(c, f, db, now, backend, requested, S, project, done, ready, info, shots)
    except Exception as e:
        for d in (done, ready, info, shots):          # leave nothing half made behind
            shutil.rmtree(d, ignore_errors=True)
        if isinstance(e, (ValueError, RuntimeError)):  # a picture or a text that doesn't work out
            return {"built": None, "problems": [str(e)]}
        raise


def _make(c, f, db, now, backend, requested, S, project, done, ready, info, shots) -> dict:
    for d in (done, ready, info):
        d.mkdir(parents=True, exist_ok=True)
    _, accent, save_for = formats.GROUPS[f.group]
    art, count = Art(shots), len(features.posts(db))
    flip, looks = count % 2 == 1, priorities.VISUALS["feature"]
    style = looks.index(priorities.visual("feature", looks[count % 3]))
    out: list[tuple[Path, str, str, str]] = []           # file, name, text, link
    slides, found, subject, n = c["slides"], c["found"], c["subject"], len(c["slides"])
    own = [art.of(k, r) for k, r in found]
    pool = art.pool(subject) if f.shape == "points" else []
    lines: list[str] = []
    star = None                          # the one character a post is about

    def foot(s: dict) -> str:
        who = list(dict.fromkeys(x["publisher"] for x in s.get("sources") or []))[:3]
        if f.stance == "fact":
            return "Source: " + ", ".join(who)
        return FOOT[f.stance] + (f"  •  Facts: {', '.join(who)}" if who and f.stance == "opinion" else "")

    def add(path: Path, name: str, text: str = "", link: str = "") -> None:
        out.append((path, name, text, link))

    def file(tag: str) -> Path:
        return done / f"{len(out) + 1:02d}_{re.sub(r'[^A-Za-z0-9]+', '_', tag)[:40].strip('_')}.png"

    link = lambda k, r: (f"https://anilist.co/character/{r['id']}" if k == "character" else r["siteUrl"]) if r else ""
    label = {"opinion": "Opinion"}.get(f.stance)

    if c["spoilers"]:
        first = next((p for p in own if p is not None), None) or (pool or [None])[0] or (art.of(*c["sides"]["left"]) if c["sides"] else None)
        add(fs.spoilers(first, c["spoilers"], accent, file("spoilers")), "Spoiler warning", c["spoilers"])

    if f.shape == "points":
        extra = iter(pool * 8)
        # a post about one person shows that person throughout: a random still would show someone else
        people = {r["id"]: r for k, r in found if k == "character"}
        star = art.character(next(iter(people.values()))) if len(people) == 1 and f.group == "character" else None
        for i, s in enumerate(slides, 1):
            pic = own[i - 1] or star or next(extra, None)
            chip = f"{label} {i} of {n}" if label else f"{i} of {n}"
            add(fs.point(pic, chip, s["heading"], s["text"], foot(s), accent, flip != (star is not None and i % 2 == 0), file(s["heading"])), s["heading"], s["text"], link(*found[i - 1]))
            lines.append(f"{i}. {s['heading']}")
    elif f.shape == "cast":                       # in the order given, without places
        for i, s in enumerate(slides, 1):
            add(fs.point(own[i - 1], f"{i} of {n}", s["name"], s["text"], foot(s), accent, flip, file(s["name"])), s["name"], s["text"], link(*found[i - 1]))
            lines.append(f"• {s['name']}")
    elif f.shape == "versus":
        (lk, l), (rk, r) = c["sides"]["left"], c["sides"]["right"]
        a, b = art.of(lk, l), art.of(rk, r)
        adapt = f.group == "adaptation"
        tags = (media_mod.of(l).noun, "Anime") if adapt else (c["left"]["name"], c["right"]["name"])
        if c["hook"]:
            add(fs.versus(a, b, tags, label or "Side by side", c["hook"], None, FOOT.get(f.stance, ""), accent, file("versus")),
                f"{tags[0]} vs {tags[1]}", c["hook"], link(lk, l))
        still, more = (art.stills(r) if adapt else []), ([x for x in (art.banner(l),) if x] if adapt else [])
        for i, s in enumerate(slides, 1):
            left = a if not more or i % 2 else more[0]
            right = still[(i - 1) % len(still)] if still else b
            add(fs.versus(left, right, tags, f"Round {i}" if not adapt else f"{i} of {n}", s["heading"], (s["left"], s["right"]), foot(s), accent, file(s["heading"])),
                s["heading"], f"{tags[0]}: {s['left']} {tags[1]}: {s['right']}", link(rk, r))
            lines.append(f"{i}. {s['heading']}")
        own = [a, b]
    elif f.shape == "picks":
        cards = []
        for i, (s, entry) in enumerate(zip(slides, c["picks"]), 1):
            r = pipeline.make_one(entry, project, rank=90 + i, show_media=c["media"] == "mixed")
            if not r:
                raise RuntimeError(f"No good official pictures for {s['title']}; replace it")
            card = Image.open(r["image"]).convert("RGB")
            card.load()
            Path(r["image"]).unlink()
            cards.append(r)
            name = r["info"].display_title
            add(fs.pick(card, f"{i} of {n}", s["reason"], accent, file(name)), name, s["reason"], entry["siteUrl"])
            lines.append(f"{i}. {name} ({r['info'].release_year}) • {r['info'].episodes_label}")
        own = [art.cover(m) for m in c["picks"]]

    pics = list({id(p): p for p in own if p is not None}.values()) or pool        # each picture once
    shown = pics if f.shape != "points" or len(pics) > 1 or star else [*pics, *pool][:4]
    head = fs.opening(shown, style, formats.GROUPS[f.group][0],
                      c["title"], c["hook"] if f.shape != "versus" else "", accent, done / "00_Opening.png")
    sources = list(dict.fromkeys(s["publisher"] for s in c["sources"]))
    note = " ".join(x for x in ({"opinion": "Picks and verdicts are opinions."}.get(f.stance, ""),
                                "Pictures: official art and stills listed on AniList. All rights belong to their owners.") if x)
    end = fs.closing((pics or [None])[0], f.question, save_for, sources[:7], note, accent, done / "99_Closing.png")

    for p in [head, *(x[0] for x in out), end]:
        img = Image.open(p)
        if img.size != (W, H):
            raise RuntimeError(f"{p.name} is {img.size}, not 1080x1920")
        img.convert("RGB").save(ready / f"{p.stem}.jpg", "JPEG", quality=95, subsampling=0, optimize=True)
    cap = _caption(c, f, lines, sources, save_for)
    for folder in (ready, info):
        (folder / "caption.txt").write_text(cap["caption"])
    (ready / "instagram.txt").write_text(cap["instagram"])
    rec = features.record(c, project, now, art.log[0]["source_url"] if art.log else "", requested)
    series = [{"title": name, "media": c["media"] if c["media"] != "mixed" else "anime", "anilist_id": None, "year": None, "facts": "", "genres": [],
               "synopsis": text, "url": url, "file": p.name} for p, name, text, url in out]
    summary = {"project": project, "topic": c["title"], "mode": "feature", "media": c["media"], "category": f.category, "question": f.question,
               "visual": looks[style] if len(shown) > 1 else "card" if shown else "words",
               "feature": {"format": f.key, "stance": f.stance, "spoilers": c["spoilers"], "sources": rec["sources"]}, "spares": [], "series": series,
               "images": [str(head), *(str(x[0]) for x in out), str(end)], "caption": cap, "art": art.log, "evidence": c["sources"]}
    (info / "project.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False))
    shots.mkdir(parents=True, exist_ok=True)
    (shots / "sources.json").write_text(json.dumps(art.log, indent=2, ensure_ascii=False))
    if c["picks"]:              # these series count as recommended, so nothing recommends them again
        history.add([{"anilist_id": m["id"], "title": features.display("series", m), "project": project, "topic": c["title"],
                      "franchise_ids": sorted(info_mod.franchise_ids(m)), "category": f.category, "post_media": c["media"], "media": media_mod.of(m).key}
                     for m in c["picks"]])
    names = c["seriesNames"][:12]
    files = features.write_record(rec, {f"history/{bundle.post_id(project)}": {"title": c["title"], "date": now.date().isoformat(), "media": c["media"],
                                                                                "category": f.category, "series": names}})
    if backend == "api":
        drive.upload_api(project)
    elif backend == "local":
        drive.sync_local(project)
    else:
        drive.write_manifest(project)
    return {"built": project, "title": c["title"], "slides": len(out) + 2, "history_changed": bool(c["picks"]), "caption": cap["caption"], "save_after_upload": files}


def _caption(c: dict, f: formats.Format, lines: list[str], sources: list[str], save_for: str) -> dict:
    head = [c["title"]]
    if c["spoilers"]:
        head += ["", f"⚠️ Spoilers: {c['spoilers']}"]
    if f.stance in FOOT:
        head += ["", FOOT[f.stance] + "."]
    body = "\n".join([*head, "", *lines, "", f"{f.question} Tell me in the comments ⬇️", f"Save this for your {save_for} 📌",
                      *(["", "Sources: " + ", ".join(sources[:7])] if sources else [])])
    group = {"character": "animecharacters", "details": "animedetails", "adaptation": "mangavsanime",
             "explained": "animeexplained", "similar": "animerecommendations"}[f.group]
    base = {"anime": ["#anime", "#animetiktok"], "manga": ["#manga", "#mangatok"], "manhwa": ["#manhwa", "#webtoon"], "manhua": ["#manhua", "#webtoon"],
            "mixed": ["#anime", "#manga", "#manhwa"]}[c["media"]]
    tags = [*base, f"#{group}", *("#" + re.sub(r"[^a-z0-9]", "", news._core(_short(s))) for s in c["seriesNames"][:5]), "#fyp"]
    tags = [t for t in dict.fromkeys(tags) if 3 <= len(t) <= 30]
    return {"caption": body + "\n\n" + " ".join(tags), "hashtags": tags,
            "instagram": body + "\n\n" + " ".join(t for t in tags if t not in caption_mod.TIKTOK_ONLY)}
