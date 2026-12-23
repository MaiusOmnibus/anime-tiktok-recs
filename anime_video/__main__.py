"""python -m anime_video render data/video/plans/<plan>.json [--draft]"""
from __future__ import annotations
import argparse, json
from pathlib import Path
from . import qc, render

ROOT = Path(__file__).resolve().parent.parent


def load_plan(path: str) -> dict:
    plan = json.loads(Path(path).read_text())
    registry = json.loads((ROOT / "data/video/sources.json").read_text())
    used = {s["src"] for g in plan["segments"] for s in g.get("shots", [g])}
    plan["sources"] = {k: {**registry[k], "path": str(ROOT / registry[k]["path"])} for k in used}
    for k, s in plan["sources"].items():
        if not qc.permission_ok(s):
            raise SystemExit(f"{k}: no recorded licence that allows editing and reposting; refusing to render")
    return plan


def main():
    ap = argparse.ArgumentParser(prog="anime_video")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render")
    r.add_argument("plan")
    r.add_argument("--draft", action="store_true", help="fast, larger file")
    a = ap.parse_args()
    plan = load_plan(a.plan)
    out = ROOT / "output/videos" / plan["id"] / f"{plan['id']}.mp4"
    report = render.render(plan, out, "ultrafast" if a.draft else "medium")
    result = qc.check(out, plan, report)
    (out.parent / "report.json").write_text(json.dumps({**result, "render": report}, indent=1))
    print(json.dumps(result, indent=1))
    print(out)


if __name__ == "__main__":
    main()
