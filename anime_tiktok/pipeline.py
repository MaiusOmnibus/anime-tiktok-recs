"""End-to-end workflow: topic -> anime -> verified info -> screenshots ->
images -> caption -> Drive staging/upload."""
from __future__ import annotations

import json
import re
import shutil
from datetime import date
from pathlib import Path

from . import caption as caption_mod
from . import comics, compose, config, drive, history, info as info_mod, priorities, screenshots, topic as topic_mod


def log(msg: str) -> None:
    print(msg, flush=True)


def project_name(topic: str, day: date | None = None) -> str:
    day = day or date.today()
    clean = re.sub(r"[\\/:*?\"<>|]+", "", topic).strip()
    return f"{day.isoformat()} - {clean}"


def make_one(media: dict, project: str, rank: int | None = None, preferred_genres=None,
             show_media: bool = False) -> dict | None:
    """Builds one finished image. Returns a result dict or None if the anime
    doesn't have enough usable screenshots."""
    if media.get("type") == "MANGA" and (comics.current_chapters(media) or 0) < comics.MIN_CHAPTERS:
        log(f"  • {media['title'].get('english') or media['title']['romaji']}\n    ✗ no reliable chapter count - skipped")
        return None
    info = info_mod.build_info(media, preferred_genres)
    title_slug = info_mod.slug(info.display_title)
    log(f"  • {info.display_title} ({info.release_year}) - {info.episodes_label}, "
        f"{info.genre_label}, {info.status_label}")
    S = drive.ensure_staging()
    orig_dir = S / "Original Screenshots" / project / title_slug
    if info.media != "anime":
        return _make_comic(media, info, project, rank, orig_dir, title_slug, show_media)
    cand_dir = orig_dir / "candidates"
    cands = screenshots.gather(media, cand_dir, info.episodes)
    if len(cands) < config.MIN_CANDIDATES:
        log(f"    ✗ only {len(cands)} candidate screenshots (need {config.MIN_CANDIDATES}) - skipped")
        shutil.rmtree(orig_dir, ignore_errors=True)
        return None
    chosen, all_c = screenshots.select_best(cands, info.episodes)
    if len(chosen) < 2:
        log(f"    ✗ fewer than 2 screenshots passed quality checks - skipped")
        shutil.rmtree(orig_dir, ignore_errors=True)
        return None
    rejected = sum(1 for c in all_c if c.rejected)
    log(f"    {len(all_c)} candidates, {rejected} rejected, picked ep "
        f"{', '.join(f'{c.episode:g}' if c.episode is not None else '?' for c in chosen)}")
    selected_paths = screenshots.copy_originals(chosen, orig_dir)
    screenshots.save_report(chosen, all_c, orig_dir / "screenshot_analysis.json")
    sources = {
        "anime": info.display_title, "anilist_id": info.anilist_id, "mal_id": info.mal_id,
        "verification_of_screenshots": "Each screenshot URL was listed for this exact AniList/MAL "
                                       "entry by the database API (provenance check).",
        "selected": [{"file": Path(p).name, "source_url": c.source_url, "source_type": c.source,
                      "episode": c.episode, "episode_title": c.episode_title,
                      "listed_by": c.metrics.get("listed_by"), "permission": c.permission,
                      "score": c.score}
                     for p, c in zip(selected_paths, chosen)],
        "all_candidates": [{"source_url": c.source_url, "episode": c.episode,
                            "rejected": c.rejected, "score": c.score} for c in all_c],
    }
    (orig_dir / "sources.json").write_text(json.dumps(sources, indent=2, ensure_ascii=False))

    filename = info_mod.output_filename(info)
    if rank is not None:
        filename = f"{rank:02d}_{filename}"
    out = S / "Finished Images" / project / filename
    top, bottom = chosen[0], chosen[1]
    # (order already chosen so characters stay clear of the title band)
    compose.render(top.path, top.faces, bottom.path, bottom.faces, info.display_title,
                   info.info_line(show_media), out,
                   top.metrics.get("content_box"), bottom.metrics.get("content_box"))
    info_dir = S / "Anime Information" / project
    info_dir.mkdir(parents=True, exist_ok=True)
    rec = info.to_dict() | {"image": filename, "screenshots": sources["selected"]}
    (info_dir / f"{title_slug}.json").write_text(json.dumps(rec, indent=2, ensure_ascii=False))
    for w in info.warnings:
        log(f"    ! {w}")
    return {"info": info, "image": out, "media": media}


def _make_comic(media: dict, info, project: str, rank: int | None, orig_dir: Path, title_slug: str,
                show_media: bool) -> dict | None:
    S = drive.STAGING_ROOT
    filename = ("" if rank is None else f"{rank:02d}_") + info_mod.output_filename(info)
    out = S / "Finished Images" / project / filename
    selected = comics.make_slide(media, info, out, orig_dir, info.info_line(show_media))
    if not selected:
        log("    ✗ no official art good enough - skipped")
        return None
    comics.write_sources(info, selected, orig_dir)
    log(f"    art: {', '.join(s['source_type'] for s in selected)}")
    info_dir = S / "Anime Information" / project
    info_dir.mkdir(parents=True, exist_ok=True)
    (info_dir / f"{title_slug}.json").write_text(json.dumps(
        info.to_dict() | {"image": filename, "screenshots": selected}, indent=2, ensure_ascii=False))
    return {"info": info, "image": out, "media": media}


def run_topic(topic: str, backend: str = "manifest", allow_repeats: bool = False) -> dict:
    project = project_name(topic)
    log(f"Project: {project}")
    q = topic_mod.parse(topic, date.today().year)
    log(f"Parsed topic: count={q.count} mode={q.mode} genres={q.genres} tags={q.tags} like={q.like_title}")
    exclude = set() if allow_repeats else history.used_ids()
    pool = topic_mod.find_anime(q, exclude)
    log(f"{len(pool)} eligible anime found; building {q.count} images")
    results = []
    for media in pool:
        if len(results) >= q.count:
            break
        r = make_one(media, project, rank=len(results) + 1, preferred_genres=q.preferred_genres)
        if r:
            results.append(r)
    if not results:
        raise RuntimeError("No anime matched the topic with enough usable screenshots.")
    if len(results) < q.count:
        log(f"! Only {len(results)} of {q.count} anime had verified info and enough screenshots.")
    return finish(project, topic, q.mode, q.genres + q.tags, results, backend)


def run_titles(titles: list[str], topic: str, backend: str = "manifest") -> dict:
    project = project_name(topic)
    results = []
    for t in titles:
        media = info_mod.resolve(t)
        r = make_one(media, project, rank=len(results) + 1 if len(titles) > 1 else None)
        if r:
            results.append(r)
    return finish(project, topic, "best", [], results, backend)


def _brief(r: dict) -> dict:
    i = r["info"]
    return {"title": i.display_title, "alternative_titles": i.alternative_titles[:4], "media": i.media,
            "anilist_id": i.anilist_id, "year": i.release_year, "facts": i.episodes_label, "genres": i.prominent_genres,
            "synopsis": i.synopsis[:400], "url": i.anilist_url, "file": Path(r["image"]).name}


def finish(project: str, topic: str, mode: str, terms: list[str], results: list[dict], backend: str,
           hook: str | None = None, hashtags: list[str] | None = None, meta: dict | None = None,
           question: str = "", kind: str = "anime", spares: list[dict] = (), opening: bool = False,
           closing: bool = False) -> dict:
    S = drive.STAGING_ROOT
    infos = [r["info"] for r in results]
    cap = caption_mod.build(topic, mode, infos, terms, hook, hashtags, question, kind)
    info_dir = S / "Anime Information" / project
    (info_dir / "caption.txt").write_text(cap["caption"])
    ready = S / "Ready to Post" / project
    ready.mkdir(parents=True, exist_ok=True)
    from PIL import Image
    extra = []
    if opening:
        look = priorities.visual("list", "strips")
        base = compose.opening_base([r["image"] for r in results], look)
        base.save(info_dir / "opening_base.jpg", quality=92)      # lets the dashboard redraw an edited title
        extra.append(compose.opening_slide(base, topic, len(results), results[0]["image"].parent / "00_Opening.png"))
    if closing:
        extra.append(compose.closing_slide(results[-1]["image"], question or "Which one is your favourite?",
                                           results[0]["image"].parent / "99_Closing.png"))
    for r in [*results, *({"image": e} for e in extra)]:
        # TikTok photo posts accept JPEG/WebP only (PNG is rejected)
        Image.open(r["image"]).convert("RGB").save(ready / (r["image"].stem + ".jpg"), "JPEG",
                                                   quality=95, subsampling=0, optimize=True)
    (ready / "caption.txt").write_text(cap["caption"])
    (ready / "instagram.txt").write_text(cap["instagram"])
    tmpl = S / "Reference Templates" / "layout_template.png"
    if not tmpl.exists():
        compose.reference_template(tmpl)
    summary = {
        "project": project, "topic": topic, "mode": mode,
        "media": kind, "category": (meta or {}).get("category"), "question": question,
        "spares": [_brief(s) for s in spares], "series": [_brief(r) for r in results],
        "anime": [{"title": i.display_title, "anilist_id": i.anilist_id, "episodes": i.episodes,
                   "genre": i.primary_genre, "genres": i.prominent_genres, "year": i.release_year, "status": i.status_label}
                  for i in infos],
        "images": [str(r["image"]) for r in results], **({"visual": look} if opening else {}),
        "caption": cap,
    }
    (info_dir / "project.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False))
    history.add([{"anilist_id": i.anilist_id, "title": i.display_title, "project": project,
                  "topic": topic, "franchise_ids": sorted(info_mod.franchise_ids(r["media"])), **(meta or {}),
                  **({"media": r["info"].media} if meta else {}), **({"spare": True} if r in spares else {})}
                 for r in [*results, *spares] for i in [r["info"]]])

    if backend == "api":
        summary["drive_link"] = drive.upload_api(project)
    elif backend == "local":
        summary["drive_link"] = str(drive.sync_local(project))
    else:
        summary["upload_manifest"] = str(drive.write_manifest(project))
    log("\nCaption:\n" + cap["caption"])
    for k in ("drive_link", "upload_manifest"):
        if k in summary:
            log(f"\n{k}: {summary[k]}")
    return summary
