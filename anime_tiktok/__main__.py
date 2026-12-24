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
    au = sub.add_parser("auto", help="choose category, title and anime automatically and build the images")
    au.add_argument("--research", help="JSON file with researched picks (see DAILY_RUN.md)")
    au.add_argument("--category", help="force one category")
    au.add_argument("--backend", default=default_backend, choices=["api", "local", "manifest"])

    ti = sub.add_parser("titles", help="build images for specific anime titles or AniList ids")
    ti.add_argument("titles", nargs="+")
    ti.add_argument("--topic", default=None)
    ti.add_argument("--backend", default=default_backend, choices=["api", "local", "manifest"])

    sh = sub.add_parser("short", help="make a vertical YouTube Shorts video from a project's cards")
    sh.add_argument("project")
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
        from . import autopilot
        print(json.dumps(autopilot.plan(a.category), indent=2, ensure_ascii=False))
    elif a.cmd == "auto":
        from . import autopilot
        res = autopilot.run(a.research, a.category, a.backend)
        print(json.dumps({k: v for k, v in res.items() if k != "caption"}, indent=2, ensure_ascii=False))
    elif a.cmd == "titles":
        topic = a.topic or (a.titles[0] if len(a.titles) == 1 else f"{len(a.titles)} anime recommendations")
        res = pipeline.run_titles(a.titles, topic, a.backend)
        print(json.dumps({k: v for k, v in res.items() if k != "caption"}, indent=2, ensure_ascii=False))
    elif a.cmd == "short":
        from . import video
        print(video.build(a.project))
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
