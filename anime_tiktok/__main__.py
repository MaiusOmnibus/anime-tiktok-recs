"""Command line interface.

  python -m anime_tiktok plan                       # what the rotation picks next
  python -m anime_tiktok auto [--research FILE]     # build it
  python -m anime_tiktok topic "5 underrated isekai anime" [--backend api|local|manifest]
  python -m anime_tiktok titles "Sonny Boy" "Odd Taxi" --topic "2 mind-bending anime"
  python -m anime_tiktok short "2026-12-19 - 5 underrated isekai anime"
  python -m anime_tiktok history
  python -m anime_tiktok mark-posted "2026-12-19 - 5 underrated isekai anime"
  python -m anime_tiktok drive-auth [--url REDIRECTED_URL]
  python -m anime_tiktok template
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone

from . import media as media_mod


def main(argv=None):
    p = argparse.ArgumentParser(prog="anime_tiktok")
    sub = p.add_subparsers(dest="cmd", required=True)
    default_backend = os.environ.get("ANIME_TIKTOK_DRIVE_BACKEND", "manifest")

    t = sub.add_parser("topic", help="research a topic and build all images")
    t.add_argument("topic")
    t.add_argument("--backend", default=default_backend, choices=["api", "local", "manifest"])
    t.add_argument("--allow-repeats", action="store_true")

    pl = sub.add_parser("plan", help="show the next category in the rotation, with a shortlist")
    pl.add_argument("--category")
    pl.add_argument("--media", choices=media_mod.KINDS)
    pl.add_argument("--settings", help="JSON file with the dashboard's settings")
    au = sub.add_parser("auto", help="choose category, title and anime automatically and build the images")
    au.add_argument("--research", help="JSON file with researched picks (see DAILY_RUN.md)")
    au.add_argument("--category", help="force one category")
    au.add_argument("--media", choices=media_mod.KINDS, help="force a media type; mixed combines all four")
    au.add_argument("--settings", help="JSON file with the dashboard's settings")
    au.add_argument("--backend", default=default_backend, choices=["api", "local", "manifest"])

    ti = sub.add_parser("titles", help="build images for specific anime titles or AniList ids")
    ti.add_argument("titles", nargs="+")
    ti.add_argument("--topic", default=None)
    ti.add_argument("--backend", default=default_backend, choices=["api", "local", "manifest"])

    sh = sub.add_parser("short", help="make a vertical YouTube Shorts video from a project's cards")
    sh.add_argument("project")
    bu = sub.add_parser("bundle", help="pack a finished post for the dashboard")
    bu.add_argument("project")
    bu.add_argument("--ids", help="JSON file with the uploaded file ids")
    rs = sub.add_parser("reshort", help="remake the Short of a post that was edited on the dashboard")
    rs.add_argument("folder", help="folder with that post's 01.jpg to 05.jpg")
    rs.add_argument("--title", required=True)
    ft = sub.add_parser("features", help="characters, hidden details, manga vs anime, explainers and similar series (see FEATURES.md)")
    ft.add_argument("step", choices=["plan", "check", "build"])
    ft.add_argument("file", nargs="?", help="script.json, for check and build")
    ft.add_argument("--db", help="the dashboard's features collection, as saved by db_list")
    ft.add_argument("--settings", help="JSON file with the dashboard's settings")
    ft.add_argument("--posts", help="the dashboard's posts collection; it decides which category comes next")
    ft.add_argument("--skip", nargs="*", default=[], help="categories to pass over, when nothing could be verified for them")
    ft.add_argument("--format", help="plan one format, for a request")
    ft.add_argument("--media", choices=media_mod.KINDS)
    ft.add_argument("--requested", action="store_true", help="the owner asked for it, so it doesn't count in the rotation")
    ft.add_argument("--backend", default=default_backend, choices=["api", "local", "manifest"])
    nw = sub.add_parser("news", help="find, check and build news posts (see NEWS_RUN.md)")
    nw.add_argument("step", choices=["scan", "check", "plan", "build"])
    nw.add_argument("file", nargs="?", help="stories.json, for check")
    nw.add_argument("--db", help="the dashboard's news collection, as saved by db_list")
    nw.add_argument("--settings", help="JSON file with the dashboard's settings")
    nw.add_argument("--backend", default=default_backend, choices=["api", "local", "manifest"])
    nw.add_argument("--posts", help="the dashboard's posts collection, to keep news to its share of the week")
    pr = sub.add_parser("priorities", help="how posts are shared out between the categories")
    pr.add_argument("step", choices=["today", "review"])
    pr.add_argument("--posts", required=True, help="the dashboard's posts collection, as saved by db_list")
    pr.add_argument("--metrics", nargs="+", help="for review: saved answers of Buffer's list_posts with includeMetrics")
    pr.add_argument("--settings", help="JSON file with the dashboard's settings; priorities.json is read from beside it")
    sub.add_parser("history-records", help="past posts as files for the dashboard")
    sub.add_parser("catalog", help="the category list for the dashboard, as JSON")
    sub.add_parser("history", help="list previously used anime")
    mp = sub.add_parser("mark-posted", help="move a project from Ready to Post to Already Posted")
    mp.add_argument("project")
    mp.add_argument("--backend", default=default_backend, choices=["api", "local", "manifest"])
    da = sub.add_parser("drive-auth", help="authorise Google Drive API access")
    da.add_argument("--url", help="the full http://localhost... URL you were redirected to")
    sub.add_parser("template", help="write the reference layout template")

    a = p.parse_args(argv)
    from . import drive, history, pipeline

    if a.cmd == "topic":
        res = pipeline.run_topic(a.topic, a.backend, a.allow_repeats)
        print(json.dumps({k: v for k, v in res.items() if k != "caption"}, indent=2, ensure_ascii=False))
    elif a.cmd == "plan":
        from . import autopilot, settings
        settings.load(a.settings)
        print(json.dumps(autopilot.plan(a.category, a.media), indent=2, ensure_ascii=False))
    elif a.cmd == "auto":
        from . import autopilot, settings
        settings.load(a.settings)
        res = autopilot.run(a.research, a.category, a.backend, a.media)
        print(json.dumps({k: v for k, v in res.items() if k != "caption"}, indent=2, ensure_ascii=False))
    elif a.cmd == "titles":
        topic = a.topic or (a.titles[0] if len(a.titles) == 1 else f"{len(a.titles)} anime recommendations")
        res = pipeline.run_titles(a.titles, topic, a.backend)
        print(json.dumps({k: v for k, v in res.items() if k != "caption"}, indent=2, ensure_ascii=False))
    elif a.cmd == "features":
        from . import features, features_build, priorities, settings
        settings.load(a.settings)
        if a.step != "plan" and not a.file:
            p.error(f"features {a.step} needs a script file")
        db = features.load_db(a.db)
        res = (features.plan(db, a.format, a.media, made=priorities.load_posts(a.posts), skip=set(a.skip)) if a.step == "plan" else features.check_file(a.file, a.db) if a.step == "check" else
               features_build.build(json.loads(open(a.file).read()), db, backend=a.backend, requested=a.requested))
        print(json.dumps(res, indent=1, ensure_ascii=False))
        if a.step != "plan" and (res.get("problems")):
            return 1
    elif a.cmd == "news":
        from . import news, news_build, priorities, settings
        settings.load(a.settings)
        room = not a.posts or priorities.news_room(priorities.load_posts(a.posts), datetime.now(timezone.utc))
        if a.step == "check" and not a.file:
            p.error("news check needs a stories file")
        res = (news.scan(a.db) if a.step == "scan" else news.check_file(a.file, a.db) if a.step == "check" else
               news.plan(news.load_db(a.db), room=room) if a.step == "plan" else news_build.build(a.db, backend=a.backend, room=room))
        print(json.dumps(res, indent=1, ensure_ascii=False))
    elif a.cmd == "priorities":
        from . import priorities, settings
        settings.load(a.settings)
        if a.step == "review" and not a.metrics:
            p.error("priorities review needs --metrics")
        res = priorities.today(priorities.load_posts(a.posts)) if a.step == "today" else priorities.run_review(a.posts, a.metrics)
        print(json.dumps(res, indent=1, ensure_ascii=False))
    elif a.cmd == "short":
        from . import video
        print(video.build(a.project))
    elif a.cmd == "reshort":
        from pathlib import Path
        from . import video
        cards = [c for c in sorted(Path(a.folder).glob("[0-9][0-9].jpg")) if c.stem not in ("00", "99")]
        print(video.render(cards, a.title.upper(), Path(a.folder) / "short.mp4", a.title))
    elif a.cmd == "history-records":
        from . import bundle
        print(json.dumps(bundle.write_history(), indent=1))
    elif a.cmd == "catalog":
        from . import categories
        print(json.dumps({"list": categories.catalog()}, ensure_ascii=False))
    elif a.cmd == "bundle":
        from . import bundle
        ids = json.loads(open(a.ids).read()) if a.ids else None
        print(json.dumps(bundle.build(a.project, ids), indent=2))
    elif a.cmd == "history":
        for e in history.load():
            print(f"{e['date']}  {e['title']:<45} {e['project']}  {'posted ' + e['posted'] if e.get('posted') else ''}")
    elif a.cmd == "mark-posted":
        drive.mark_posted(a.project, a.backend)
        print(f"{history.mark_posted(a.project)} entries marked as posted")
    elif a.cmd == "drive-auth":
        res = drive.authorize(a.url)
        if a.url:
            print("Google Drive authorised. Token saved to credentials/token.json")
        else:
            print("Open this URL, approve access, then copy the full URL your browser is redirected to\n"
                  "(it starts with http://localhost:8765/ and will show a connection error - that's fine)\n"
                  "and run:  python -m anime_tiktok drive-auth --url '<that URL>'\n\n" + res)
    elif a.cmd == "template":
        from . import compose
        drive.ensure_staging()
        print(compose.reference_template(drive.STAGING_ROOT / "Reference Templates" / "layout_template.png"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
