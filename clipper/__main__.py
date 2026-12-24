"""Command line: python -m clipper <command>"""
import argparse, json, os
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
    a = s.add_parser("serve", help="dashboard, scheduler and worker"); a.add_argument("--port", type=int, default=8420); a.add_argument("--host", default="127.0.0.1", help="home: also other devices, if a password is set"); a.add_argument("--open", action="store_true", help="open the dashboard in the browser")
    s.add_parser("password", help="set the password for using Clipper from your phone")
    s.add_parser("models", help="download the speech and face models now")
    a = s.add_parser("work", help="run one queued job (used by the server)"); a.add_argument("job", type=int)
    o = p.parse_args()
    if o.cmd == "models":
        from . import models
        for name in models.SOURCES:
            models.path(name)
        return
    if o.cmd == "serve":
        from . import auth, server
        if o.host not in ("127.0.0.1", "localhost", "home") and not auth.enabled() and not os.environ.get("CLIPPER_PASSWORD"):
            raise SystemExit("Set CLIPPER_PASSWORD before letting other devices in")
        return server.serve(o.port, o.host, o.open)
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
    elif o.cmd == "password":
        import getpass
        from . import auth
        print("\nTo use Clipper from your phone, choose a password of at least 10 characters.\nIt is not shown while you type. Press Enter without typing to use Clipper on this computer only.")
        while pw := getpass.getpass("Password: "):
            if len(pw) < auth.MIN:
                print(f"Please use at least {auth.MIN} characters.")
            elif pw != getpass.getpass("Same password again: "):
                print("They are not the same. Try again.")
            else:
                auth.set_password(pw)
                print("Saved.")
                break
    elif o.cmd == "work":
        from . import server
        server.do_job(o.job)


main()
