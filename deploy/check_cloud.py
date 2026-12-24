"""Uses the cloud container as a phone would: signs in, pastes links, waits, and looks at the finished clips.

  python deploy/check_cloud.py http://localhost:8420     with CLIPPER_PASSWORD set
"""
import json, os, sys, time, urllib.error, urllib.request

BASE = sys.argv[1].rstrip("/")
YOUTUBE = {"url": "https://youtu.be/G5CAAY-unN4", "rights": "cc_by", "note": "Creative Commons Attribution on YouTube", "credit": "Blender, CC BY", "may_download": True, "count": 1}
ARCHIVE = {"url": "https://archive.org/details/NPC-16049", "rights": "public_domain", "note": "Marked public domain at the Internet Archive", "may_download": True, "count": 1}
COOKIE = {}                                           # kept by hand: the server marks it as "only over HTTPS", which this local test does not have


def call(path, body=None, method=None, raw=False):
    r = urllib.request.Request(f"{BASE}/api/{path}", json.dumps(body).encode() if body is not None else None, {"Content-Type": "application/json", **COOKIE}, method=method)
    try:
        with urllib.request.urlopen(r, timeout=60) as a:
            if a.headers["Set-Cookie"]:
                assert "Secure" in a.headers["Set-Cookie"] and "HttpOnly" in a.headers["Set-Cookie"]
                COOKIE["Cookie"] = a.headers["Set-Cookie"].split(";")[0]
            return a.read() if raw else json.load(a)
    except urllib.error.HTTPError as e:
        if e.code == 400:
            return {"refused": json.load(e)["detail"]}
        raise


def follow(what, i, minutes):
    """Prints the progress that the dashboard shows. Returns the import when it and its clip job are over."""
    end, last, seen = time.time() + minutes * 60, None, set()
    while time.time() < end:
        x = next(x for x in call("imports") if x["id"] == i)
        j = x["job"] or {}
        now = f"{x['status']}: {j.get('stage') or x['note'] or ''}".split(" of ")[0].rstrip("0123456789 ")
        seen.add(j.get("progress"))
        if now != last:
            print(f"   {what} {now} {round((j.get('progress') or 0) * 100)}%", flush=True); last = now
        if x["status"] == "failed" or x["status"] == "done" and not j:
            print(f"   {len(seen)} different progress values shown")
            return x
        time.sleep(1)
    sys.exit(f"FAILED: {what} took longer than {minutes} minutes")


def bring_in(what, b):
    look = call("links", {"url": b["url"]})
    print(what, {k: look.get(k) for k in ("kind", "title", "channel")}, look["services"][0]["name"])
    assert "owner allows" in call("imports", {**b, "may_download": False})["refused"]
    i = call("imports", b)["id"]
    assert call("imports", b)["id"] == i, "pasted twice, imported twice"
    x = follow(what, i, 25)
    if x["status"] == "failed":
        return x, None
    v = next(v for v in call("videos") if v["id"] == x["video_id"])
    print("  ", {k: x[k] for k in ("title", "channel", "duration", "clips", "thumb")}, "video:", v["status"], v["error"])
    return x, v


for _ in range(90):
    try:
        urllib.request.urlopen(BASE + "/healthz", timeout=5); break
    except OSError:
        time.sleep(1)
try:
    call("clips"); sys.exit("FAILED: open without a password")
except urllib.error.HTTPError as e:
    assert e.code == 401
call("login", {"password": os.environ["CLIPPER_PASSWORD"]})
print("signed in; yt-dlp", call("settings")["ytdlp"])
assert "refused" in call("links", {"url": "file:///etc/passwd"}) and "refused" in call("links", {"url": "https://169.254.169.254/latest"})
call("settings", {"min_score": 1}, "PUT")             # this checks the plumbing, not the taste
x, v = bring_in("YouTube", YOUTUBE)
youtube = x["status"] == "done"
if not youtube:
    print("::warning::YouTube:", x["error"])
    print("   offered instead:", [w.get("name") or w["do"] for w in x["instead"]])
    x, v = bring_in("Internet Archive", ARCHIVE)
assert x["status"] == "done", x["error"]
assert x["clips"] and x["thumb"] and x["channel"] and x["duration"] and v["status"] == "processed" and v["file"] is None, "the original should be gone"
assert "already has" in call("imports", {**(YOUTUBE if youtube else ARCHIVE)})["refused"]
c = call("clips")[0]
print("clip", c["status"], c["score"], c["title"], round(c["duration"]), "s", [q for q in (c["qc"] or {}).get("checks", []) if q["status"] != "pass"])
open("clip-before.mp4", "wb").write(call(f"clips/{c['id']}/video", raw=True))
call(f"clips/{c['id']}", {"hook": "Edited after the original was deleted", "trim_start": 1}, "PATCH")
for _ in range(300):
    e = next(k for k in call("clips") if k["id"] == c["id"])
    if e["status"] != "rendering":
        break
    time.sleep(2)
assert e["status"] in ("review", "failed_qc") and c["duration"] - 1.6 < e["duration"] < c["duration"] - .4, (e["status"], e["error"], e["duration"])
open("clip-after.mp4", "wb").write(call(f"clips/{c['id']}/video", raw=True))
print("storage", call("storage"))
print("ALL PASSED, YouTube", "included" if youtube else "REFUSED THIS SERVER")
