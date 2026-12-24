"""Fetches the original video behind a page link with yt-dlp, https://github.com/yt-dlp/yt-dlp.

Only for videos whose owner allows it: `may_download` has to be confirmed for every link or creator.
What a site does not give to an anonymous visitor is not fetched. No cookies or logins are used, no browser is imitated,
no region is faked, and a "prove that you are not a bot" page counts as a no.
yt-dlp runs as its own process without Clipper's secrets, and only with the extractors of the site in question.
"""
from __future__ import annotations
import hashlib, json, os, re, shutil, subprocess, sys, threading, time, urllib.parse
from pathlib import Path
from .. import config, db, discovery, http, media

NAME, SITE = "yt-dlp", "https://github.com/yt-dlp/yt-dlp"
COST = "Free. Clipper fetches the original and does everything itself"
# kind of link: yt-dlp's extractors for it. Sites that only work with an imitated browser are left out.
SOURCES = {"youtube": "youtube", "twitch": "twitch:vod", "twitch_clip": "twitch:clips", "x": "twitter", "loom": "loom", "rumble": "Rumble,RumbleEmbed", "linkedin": "LinkedIn", "archive": "archive.org"}
MAX_HOURS, MAX_BYTES, TRIES = 4, 8e9, 3
LOOK, STALL, TOTAL = 120, 180, 2 * 3600               # seconds: reading the page, without any progress, everything


class Refused(ValueError):
    """The site or a rule says no. Trying again right away would not help. blocked: the site turned this server away."""
    def __init__(self, message, blocked=False):
        super().__init__(message)
        self.blocked = blocked


class Hiccup(Exception):
    """May work a little later. old: a newer yt-dlp may be needed."""
    def __init__(self, message, wait=60, old=False):
        super().__init__(message)
        self.wait, self.old = wait, old


SAID = [  # what yt-dlp prints: what it means
    (r"not a bot|captcha", lambda n: Refused(f"{n} turned this server away: it asks for a sign-in to prove that you are not a bot. Clipper does not get around that", True)),
    (r"DRM", lambda n: Refused("This video is copy-protected (DRM), so it cannot be used")),
    (r"private video|video is private", lambda n: Refused("This video is private")),
    (r"members[- ]only|join this channel|subscriber|premium|purchase|requires payment|paid", lambda n: Refused("This video is only for members or buyers")),
    (r"confirm your age|age[- ]restricted|inappropriate for some", lambda n: Refused(f"{n} only shows this video after an age check, so it cannot be fetched")),
    (r"available (in|from) your (country|location)|geo.?restrict", lambda n: Refused("The owner has not released this video in the country of the server")),
    (r"429|too many requests|rate.?limit", lambda n: Hiccup(f"{n} asks to slow down", 1800)),
    (r"sign in|log ?in|registered users|authentication|cookies", lambda n: Refused(f"{n} only shows this video to people who are signed in")),
    (r"premieres in|live event will|is upcoming|not currently live", lambda n: Refused("This video has not started yet")),
    (r"unavailable|removed|does not exist|no longer|404|terminated|not found", lambda n: Refused(f"{n} has no such video. It may have been deleted")),
    (r"unsupported url|no suitable extractor|not a valid url", lambda n: Refused("yt-dlp cannot open this link")),
    (r"no space left", lambda n: Refused("The server has no space left for this video")),
    (r"403|forbidden", lambda n: Hiccup(f"{n} refused to hand out the video file", 300, True)),
    (r"timed? ?out|connection|reset|resolve|5\d\d|incomplete|temporar|network|ssl", lambda n: Hiccup(f"The connection to {n} failed", 60)),
]


def explain(text, name):
    said = re.sub(r"^(\[[^\]]+\]\s*)?", "", " ".join(text.rpartition("ERROR:")[2].split())) or "no answer"      # the reason can be on the next line
    for pattern, make in SAID:
        if re.search(pattern, said, re.I):
            return make(name)
    return Hiccup(f"yt-dlp could not open it: {said.split('; please report')[0][:200]}", 60, True)


# ---- the program and its updates

def _tools() -> Path:
    p = config.HOME / "tools"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _number(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or ""))


def bundled() -> str:
    from importlib.metadata import PackageNotFoundError, version
    try:
        return version("yt-dlp")
    except PackageNotFoundError:
        return ""


def _newer() -> dict | None:
    """The update that is in use, or None when the installed version is just as new."""
    try:
        d = json.loads((_tools() / "yt-dlp.json").read_text())
        return d if _number(d["version"]) > _number(bundled()) and all((_tools() / f).exists() for f in d["files"]) else None
    except (OSError, ValueError, KeyError):
        return None


def version() -> str:
    return (_newer() or {}).get("version") or bundled()


def _env(files):
    secret = re.compile(r"^(CLIPPER|MODAL|GITHUB|AWS)_|TOKEN|SECRET|PASSWORD|_KEY$|^PYTHONPATH$", re.I)
    env = {k: v for k, v in os.environ.items() if not secret.search(k)}
    return {**env, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1", **({"PYTHONPATH": os.pathsep.join(str(_tools() / f) for f in files)} if files else {})}


def _start(args, files=None, **k):
    files = (_newer() or {}).get("files", []) if files is None else files
    return subprocess.Popen([sys.executable, "-P", "-m", "yt_dlp", *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", cwd=_tools(), env=_env(files), **k)


def _wheel(name, exact=None):
    d = http.get(f"https://pypi.org/pypi/{name}/{exact + '/' if exact else ''}json")
    w = next(u for u in d["urls"] if u["filename"].endswith("-py3-none-any.whl") and not u.get("yanked"))
    if not re.fullmatch(r"[\w.-]+\.whl", w["filename"]) or not w["url"].startswith("https://files.pythonhosted.org/"):
        raise ValueError("unexpected package address")
    return d["info"], w


def update() -> str | None:
    """Fetches the newest release of yt-dlp from PyPI. It is used only after its checksum matched and it started once."""
    info, w = _wheel("yt-dlp")
    if _number(info["version"]) <= _number(version()):
        return None
    need = next((m[1] for r in info["requires_dist"] or [] if (m := re.match(r"yt-dlp-ejs==([\w.]+)", r))), None)
    files = []
    for w in [w] + ([_wheel("yt-dlp-ejs", need)[1]] if need else []):
        f, part = _tools() / w["filename"], _tools() / (w["filename"] + ".part")
        try:
            with discovery._open(w["url"]) as r:
                data = r.read(50 << 20)
            if hashlib.sha256(data).hexdigest() != w["digests"]["sha256"]:
                raise ValueError("the download of the yt-dlp update was damaged")
            part.write_bytes(data)
            part.replace(f)
        finally:
            part.unlink(missing_ok=True)
        files.append(w["filename"])
    p = _start(["--ignore-config", "--version"], files)
    out, err = p.communicate(timeout=60)
    if p.returncode or _number(out) != _number(info["version"]):
        raise ValueError(f"yt-dlp {info['version']} does not start, so {version()} stays in use")
    tmp = _tools() / "yt-dlp.json.part"
    tmp.write_text(json.dumps({"version": info["version"], "files": files}))
    tmp.replace(_tools() / "yt-dlp.json")
    for old in _tools().glob("yt_dlp*.whl"):
        if old.name not in files:
            old.unlink(missing_ok=True)
    db.log("import", f"yt-dlp updated to {info['version']}")
    return info["version"]


# ---- one video

def _args(kind):
    exe = "deno.exe" if os.name == "nt" else "deno"
    deno = next((p for p in (Path(sys.executable).parent / exe, shutil.which("deno")) if p and Path(p).exists()), None)
    return ["--ignore-config", "--no-plugin-dirs", "--no-cache-dir", "--no-cookies", "--no-playlist", "--color", "never", "--use-extractors", SOURCES[kind], "--xff", "never",
            "--socket-timeout", "20", "--retries", "4", "--fragment-retries", "4", "--extractor-retries", "2", "--file-access-retries", "3", "--retry-sleep", "exp=1:20", "--abort-on-unavailable-fragments",
            *(["--js-runtimes", f"deno:{deno}"] if deno else [])]


PICK = ["-f", "bv*+ba/b", "-S", "res:1080,vcodec:h264,acodec:aac", "--merge-output-format", "mp4/mkv"]      # best up to 1080p, joined without a loss


def look(kind, name, url) -> dict:
    """Everything the page says about the video. Raises Refused for what we must not or cannot use."""
    p = _start([*_args(kind), *PICK, "--dump-single-json", "--no-warnings", "--", url])
    try:
        out, err = p.communicate(timeout=LOOK)
    except subprocess.TimeoutExpired:
        p.kill(); p.communicate()
        raise Hiccup(f"{name} did not answer in time") from None
    if p.returncode:
        raise explain(err, name)
    try:
        d = json.loads(out)
    except ValueError:
        raise Hiccup("yt-dlp gave no usable answer", 60, True) from None
    return d


def allowed(d, kind, name, basis):
    """Rules that apply before a single byte of the video is fetched."""
    if d.get("_type", "video") != "video":
        raise Refused("This link holds several videos. Paste the link of one of them")
    if d.get("live_status") in ("is_live", "is_upcoming", "post_live") or d.get("is_live"):
        raise Refused("This is a live stream. Paste the link again when the recording is online")
    if (d.get("age_limit") or 0) >= 18:
        raise Refused(f"{name} marks this video as adults only")
    if d.get("availability") not in (None, "public", "unlisted"):
        raise Refused(f"{name} only shows this video to some people")
    if d.get("_has_drm"):
        raise Refused("This video is copy-protected (DRM), so it cannot be used")
    if (d.get("duration") or 0) > MAX_HOURS * 3600:
        raise Refused(f"This video is longer than {MAX_HOURS} hours")
    if size(d) > MAX_BYTES:
        raise Refused(f"This video is larger than {MAX_BYTES / 1e9:.0f} GB")
    if basis == "cc_by" and kind == "youtube" and "creative commons" not in str(d.get("license") or "").lower():
        raise Refused("YouTube does not list this video as Creative Commons. If the owner gave you permission, choose that and say where it is written")


def size(d) -> float:
    return sum(f.get("filesize") or f.get("filesize_approx") or 0 for f in d.get("requested_formats") or [d])


def facts(d) -> dict:
    t = d.get("thumbnail")
    who = next((str(d[k]) for k in ("channel", "creator", "uploader") if d.get(k) and not re.search(r"\S@\S+\.\w", str(d[k]))), "")      # some sites give an email address
    return {"title": str(d.get("title") or "")[:200] or None, "duration": d.get("duration"), "channel": who[:120] or None,
            "thumb": t if str(t).startswith("https://") else None}


def fetch(d, kind, name, stem, tell=lambda part, text: None) -> Path:
    """Downloads the chosen picture and sound and joins them. `stem` is the path without an ending; a second try continues the first."""
    need, info = size(d), stem.with_suffix(".info.json")
    if shutil.disk_usage(stem.parent).free < 2.2 * need + 1e9:
        raise Refused("The server has too little free space for this video")
    info.write_text(json.dumps(d))
    p = _start([*_args(kind), *PICK, "--load-info-json", str(info), "--max-filesize", str(int(MAX_BYTES)), "--concurrent-fragments", "4", "--no-mtime", "--part", "--quiet", "--progress", "--newline",
                "--progress-delta", "1", "--progress-template", "download:P %(progress.downloaded_bytes)s %(progress.total_bytes,progress.total_bytes_estimate)s %(progress.speed)s %(progress.filename)s",
                "--print", "after_move:F %(filepath)s", "-o", str(stem).replace("%", "%%") + ".%(ext)s"])
    done, last, final, errors = {}, [time.time()], [], []

    def read():
        for line in p.stdout:
            last[0] = time.time()
            w = line.rstrip("\n").split(" ", 4)
            if w[0] == "P" and len(w) == 5:
                n = lambda s: float(s) if re.fullmatch(r"[\d.]+", s) else 0
                done[w[4]] = (n(w[1]), n(w[2]))
                got, total = sum(a for a, _ in done.values()), max(need, sum(b for _, b in done.values()))
                speed = f", {n(w[3]) / 1e6:.1f} MB/s" if n(w[3]) else ""
                tell(min(1, got / total) if total else 0, f"Downloading {got / 1e6:.0f}{f' of {total / 1e6:.0f}' if total else ''} MB{speed}")
            elif w[0] == "F":
                final.append(line.rstrip("\n")[2:])
    threads = [threading.Thread(target=read, daemon=True), threading.Thread(target=lambda: errors.extend(p.stderr), daemon=True)]
    for t in threads:
        t.start()
    began, seen = time.time(), 0
    tell(0, f"Connecting to {name}")
    try:
        while p.poll() is None:
            time.sleep(0.5)
            there = sum(f.stat().st_size for f in stem.parent.glob(stem.name + ".*") if f.exists())
            if there != seen:                         # joining prints nothing, but its file grows
                seen, last[0] = there, time.time()
            if there > 2.5 * MAX_BYTES:
                raise Refused(f"This video is larger than {MAX_BYTES / 1e9:.0f} GB")
            if time.time() - last[0] > STALL:
                raise Hiccup(f"The download from {name} stood still")
            if time.time() - began > TOTAL:
                raise Refused(f"The download took longer than {TOTAL // 3600} hours")
    finally:
        if p.poll() is None:
            p.kill(); p.wait()
        for t in threads:
            t.join(10)
    if p.returncode:
        raise explain("".join(errors), name)
    path = Path(final[-1]) if final else None
    if not path or not path.exists() or path.parent != stem.parent:
        raise Refused(f"This video is larger than {MAX_BYTES / 1e9:.0f} GB") if "larger than max-filesize" in "".join(errors) else Hiccup("The download left no file", 60, True)
    return path


def clear(stem):
    for f in stem.parent.glob(stem.name + ".*"):
        f.unlink(missing_ok=True)


def thumbnail(url, dst) -> bool:
    """A small copy for the dashboard, so that the phone does not have to ask the video site for it."""
    raw = dst.with_suffix(".raw")
    try:
        with discovery._open(urllib.parse.quote(url, safe=":/?&=%#+,;@~!$()*[]'")) as r:
            raw.write_bytes(r.read(8 << 20))
        media.run(["ffmpeg", "-v", "error", "-y", "-i", raw, "-frames:v", "1", "-vf", "scale=320:-2", dst], timeout=30)
        return True
    except Exception:                                 # never worth losing the video for
        return False
    finally:
        raw.unlink(missing_ok=True)
