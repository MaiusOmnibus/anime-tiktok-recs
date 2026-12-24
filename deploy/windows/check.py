"""Used by the Windows test on GitHub: drives a running Clipper the way the phone page does, with public-domain NASA footage."""
import http.cookiejar, json, os, socket, subprocess, sys, time, urllib.error, urllib.request

ip = socket.gethostbyname(socket.gethostname())
BASE = f"http://{ip}:8420"                      # the network address, as a phone would use it
web = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def call(path, method="GET", body=None, raw=None, headers={}):
    data = raw if raw is not None else json.dumps(body).encode() if body is not None else None
    with web.open(urllib.request.Request(BASE + "/api/" + path, data, {"Content-Type": "application/json", **headers}, method=method), timeout=120) as r:
        b = r.read()
        return json.loads(b) if "json" in r.headers["Content-Type"] else (r.status, b)


def until(what, test, limit):
    end, last = time.time() + limit, None
    while time.time() < end:
        try:
            if v := test():
                return v
            j = next((x for x in call("jobs") if x["status"] in ("running", "failed")), None)
            now = j and (j["kind"], j["status"], j["stage"], j["error"])
            if now != last:
                print("  ", now, flush=True); last = now
        except (OSError, urllib.error.URLError):
            pass
        time.sleep(2)
    sys.exit(f"FAILED: {what}")


def posted(pid):
    return next(p for p in call("posts") if p["id"] == pid)["status"] == "published"


until("start", lambda: web.open(BASE + "/healthz", timeout=5).status == 200, 90)
try:
    call("clips"); sys.exit("FAILED: open without a password")
except urllib.error.HTTPError as e:
    assert e.code == 401
call("login", "POST", {"password": os.environ["CLIPPER_PASSWORD"]})
print("signed in over the network address")
subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "725", "-t", "80", "-i", sys.argv[1], "-c", "copy", "part.mp4"], check=True)
data = open("part.mp4", "rb").read()
u = call("uploads", "POST", {"name": "ünï test.mp4", "size": len(data), "rights": "public_domain", "note": "NASA media guidelines", "credit": "NASA"})["id"]
for at in range(0, len(data), 8 << 20):
    call(f"uploads/{u}?offset={at}", "PUT", raw=data[at:at + (8 << 20)])
call(f"uploads/{u}/finish", "POST")
vid = until("import", lambda: call("videos"), 60)[0]["id"]
call(f"videos/{vid}/clip", "POST", {"count": 1})
job = until("job start", lambda: next((j for j in call("jobs") if j["kind"] == "clip" and j["status"] == "running" and j["stage"]), None), 60)
call(f"jobs/{job['id']}/stop", "POST")
until("stop", lambda: next(j for j in call("jobs") if j["id"] == job["id"])["status"] == "cancelled", 30)
print("job stopped, trying again")
call(f"jobs/{job['id']}/retry", "POST")
c = until("clip", lambda: next((c for c in call("clips") if c["status"] in ("review", "failed_qc", "error")), None), 900)
print(c["status"], c["score"], c["title"], [q for q in (c["qc"] or {}).get("checks", []) if q["status"] != "pass"], c["error"])
assert c["status"] == "review"
call(f"clips/{c['id']}", "PATCH", {"hook": "Made on Windows: 100% 'local'"})
until("edit", lambda: next(x for x in call("clips") if x["id"] == c["id"])["status"] == "review", 600)
assert call(f"clips/{c['id']}/video", headers={"Range": "bytes=0-9"})[0] == 206
call(f"clips/{c['id']}/approve", "POST")
pid = call(f"clips/{c['id']}/schedule", "POST", {"platforms": ["export"], "due": time.time()})["posts"][0]
until("post", lambda: posted(pid), 60)
# a pasted link: Clipper fetches the file itself and starts clipping
look = call("links", "POST", {"url": sys.argv[1]})
assert look["way"] == "original", look
i = call("imports", "POST", {"url": sys.argv[1], "rights": "public_domain", "note": "NASA media guidelines", "credit": "NASA"})["id"]
until("link import", lambda: next(x for x in call("imports") if x["id"] == i)["status"] == "done", 400)
job = until("clipping after the import", lambda: next((j for j in call("jobs") if j["kind"] == "clip" and j["status"] in ("queued", "running")), None), 30)
call(f"jobs/{job['id']}/stop", "POST")
print("link imported")
open("clip.mp4", "wb").write(call(f"clips/{c['id']}/video")[1])
print("ALL PASSED")
