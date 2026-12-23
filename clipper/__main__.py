"""Command line: python -m clipper <command>"""
import argparse, json
from . import db, pipeline


def main():
    p = argparse.ArgumentParser(prog="clipper")
    s = p.add_subparsers(dest="cmd", required=True)
    a = s.add_parser("import", help="register footage you may reuse")
    a.add_argument("file"); a.add_argument("--title"); a.add_argument("--rights", required=True)
    a.add_argument("--note", default=""); a.add_argument("--credit", default=""); a.add_argument("--url")
    a = s.add_parser("clip", help="find and render clips from an imported video")
    a.add_argument("video", type=int); a.add_argument("--count", type=int)
    a = s.add_parser("render", help="render a stored clip again"); a.add_argument("clip", type=int)
    a = s.add_parser("set", help="change a setting, value as JSON"); a.add_argument("key"); a.add_argument("value")
    s.add_parser("list", help="show clips")
    s.add_parser("discover", help="check creators and trending lists once")
    a = s.add_parser("serve", help="dashboard, scheduler and worker"); a.add_argument("--port", type=int, default=8420)
    o = p.parse_args()
    db.init()
    if o.cmd == "import":
        print("video", pipeline.import_file(o.file, o.title, o.rights, o.note, o.credit, url=o.url))
    elif o.cmd == "clip":
        print("clips", pipeline.make_clips(o.video, o.count))
    elif o.cmd == "render":
        pipeline.render_clip(o.clip)
    elif o.cmd == "set":
        db.save_settings({o.key: json.loads(o.value)})
    elif o.cmd == "list":
        for c in db.query("SELECT * FROM clips ORDER BY score DESC"):
            print(c["id"], c["status"], c["score"], f"{c['duration'] or 0:.0f}s", c["title"], (c["qc"] or {}).get("status"), c["file"])
    elif o.cmd == "discover":
        from . import discovery
        print(discovery.run())
    elif o.cmd == "serve":
        from . import server
        server.serve(o.port)


main()
