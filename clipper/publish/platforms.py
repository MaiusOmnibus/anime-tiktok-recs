"""One `publish_*` and one `metrics_*` function per platform, all on official APIs.

publish(clip, st) returns (external id, url). Anything raised before `commit()` is safe to retry, because
nothing can be public yet. After it, a failure is reported and never retried, so no clip is posted twice.
"""
from __future__ import annotations
import json, re, shutil, time
from pathlib import Path
from .. import config, http
from .oauth import GRAPH, token


class Rejected(Exception):
    """The platform or the settings do not allow this post. Retrying will not help."""


def caption(clip, limit):
    tags = " ".join("#" + re.sub(r"\W", "", t) for t in clip["hashtags"] or [])
    text = f"{clip['title']}\n\n{clip['description']}"
    return text[:max(0, limit - len(tags) - 2)].rstrip() + "\n\n" + tags


def publish_youtube(clip, st, commit):
    h = {"Authorization": "Bearer " + token("youtube")["access_token"]}
    data = Path(clip["file"]).read_bytes()
    clean = lambda s: s.replace("<", "").replace(">", "")
    meta = {"snippet": {"title": clean(clip["title"])[:100], "description": clean(caption(clip, 4900)), "tags": clip["hashtags"], "categoryId": "24"},
            "status": {"privacyStatus": st["privacy"], "selfDeclaredMadeForKids": False}}
    _, hd = http.request("POST", "https://www.googleapis.com/upload/youtube/v3/videos", {"uploadType": "resumable", "part": "snippet,status"},
                         {**h, "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(len(data))}, body=meta)
    commit()
    v, _ = http.request("PUT", hd["Location"], headers={**h, "Content-Type": "video/mp4"}, data=data, timeout=900)
    return v["id"], f"https://www.youtube.com/shorts/{v['id']}"


def _tt(path, body):
    r, _ = http.request("POST", "https://open.tiktokapis.com/v2/" + path, headers={"Authorization": "Bearer " + token("tiktok")["access_token"]}, body=body)
    if r.get("error", {}).get("code", "ok") != "ok":
        raise Rejected(f"TikTok: {r['error']['code']} {r['error'].get('message', '')}")
    return r["data"]


def publish_tiktok(clip, st, commit):
    data = Path(clip["file"]).read_bytes()
    if len(data) > 64_000_000:
        raise Rejected("file is over 64 MB, which needs a chunked upload")
    src = {"source": "FILE_UPLOAD", "video_size": len(data), "chunk_size": len(data), "total_chunk_count": 1}
    if st["tiktok_mode"] == "inbox":                  # arrives as a draft; you finish the post in the TikTok app
        d = _tt("post/publish/inbox/video/init/", {"source_info": src})
    else:
        info = _tt("post/publish/creator_info/query/", {})
        level = "PUBLIC_TO_EVERYONE" if st["privacy"] == "public" else "SELF_ONLY"
        if level not in info["privacy_level_options"]:
            raise Rejected(f"TikTok does not allow {level} for this account; it offers {', '.join(info['privacy_level_options'])}")
        if (clip["duration"] or 0) > info.get("max_video_post_duration_sec", 600):
            raise Rejected("clip is longer than this TikTok account may post")
        d = _tt("post/publish/video/init/", {"source_info": src, "post_info": {
            "title": caption(clip, 2100), "privacy_level": level, "disable_comment": bool(info.get("comment_disabled")),
            "disable_duet": bool(info.get("duet_disabled")), "disable_stitch": bool(info.get("stitch_disabled"))}})
    commit()
    http.request("PUT", d["upload_url"], headers={"Content-Type": "video/mp4", "Content-Range": f"bytes 0-{len(data) - 1}/{len(data)}"}, data=data, timeout=900)
    for _ in range(40):
        s = _tt("post/publish/status/fetch/", {"publish_id": d["publish_id"]})
        if s["status"] == "FAILED":
            raise Rejected(f"TikTok: {s.get('fail_reason')}")
        if s["status"] in ("PUBLISH_COMPLETE", "SEND_TO_USER_INBOX"):
            ids = s.get("publicaly_available_post_id") or []      # TikTok's own spelling
            return str(ids[0]) if ids else d["publish_id"], None
        time.sleep(5)
    return d["publish_id"], None


def _upload_meta(url, tok, data):
    http.request("POST", url, headers={"Authorization": "OAuth " + tok, "offset": "0", "file_size": str(len(data)), "Content-Type": "application/octet-stream"}, data=data, timeout=900)


def publish_instagram(clip, st, commit):
    if st["privacy"] != "public":
        raise Rejected("Instagram has no private posting. Set privacy to public to use it.")
    t = token("instagram")
    if not t.get("ig_id"):
        raise http.NotConnected("no Instagram professional account is linked to this Facebook Page")
    tok = t["access_token"]
    c, _ = http.request("POST", GRAPH + t["ig_id"] + "/media", form={"media_type": "REELS", "upload_type": "resumable", "caption": caption(clip, 2200), "access_token": tok})
    _upload_meta(c["uri"], tok, Path(clip["file"]).read_bytes())
    for _ in range(60):
        s = http.get(GRAPH + c["id"], {"fields": "status_code,status", "access_token": tok})
        if s["status_code"] == "FINISHED":
            break
        if s["status_code"] in ("ERROR", "EXPIRED"):
            raise Rejected(f"Instagram: {s.get('status')}")
        time.sleep(5)
    else:
        raise http.Unreachable("Instagram is still processing the video")
    commit()
    m, _ = http.request("POST", GRAPH + t["ig_id"] + "/media_publish", form={"creation_id": c["id"], "access_token": tok})
    try:
        url = http.get(GRAPH + m["id"], {"fields": "permalink", "access_token": tok}).get("permalink")
    except (http.ApiError, http.Unreachable):
        url = None
    return m["id"], url


def publish_facebook(clip, st, commit):
    t = token("facebook")
    tok, page = t["access_token"], GRAPH + t["page_id"] + "/video_reels"
    s, _ = http.request("POST", page, form={"upload_phase": "start", "access_token": tok})
    _upload_meta(s["upload_url"], tok, Path(clip["file"]).read_bytes())
    commit()
    http.request("POST", page, form={"upload_phase": "finish", "video_id": s["video_id"], "video_state": "PUBLISHED" if st["privacy"] == "public" else "DRAFT",
                                     "title": clip["title"], "description": caption(clip, 2000), "access_token": tok})
    return s["video_id"], f"https://www.facebook.com/reel/{s['video_id']}"


def publish_export(clip, st, commit):
    """Puts the clip and its caption in a folder, for manual posting or a Drive-synced folder."""
    base = Path(st["export_dir"]) if st["export_dir"] else config.HOME / "ready_to_post"
    d = base / f"clip_{clip['id']:04d}"
    d.mkdir(parents=True, exist_ok=True)
    commit()
    shutil.copy2(clip["file"], d / "video.mp4")
    (d / "caption.txt").write_text(caption(clip, 2200), encoding="utf-8")
    (d / "details.json").write_text(json.dumps({k: clip[k] for k in ("title", "description", "hashtags", "duration", "score")}, indent=2))
    return str(clip["id"]), str(d)


# ---- performance numbers. Missing values stay None and are never guessed.

def metrics_youtube(post):
    h, vid = {"Authorization": "Bearer " + token("youtube")["access_token"]}, post["external_id"]
    items = http.get("https://www.googleapis.com/youtube/v3/videos", {"part": "statistics", "id": vid}, h).get("items")
    if not items:
        return None
    s = items[0]["statistics"]
    out = {"views": int(s.get("viewCount", 0)), "likes": int(s["likeCount"]) if "likeCount" in s else None, "comments": int(s["commentCount"]) if "commentCount" in s else None}
    try:
        r = http.get("https://youtubeanalytics.googleapis.com/v2/reports", {
            "ids": "channel==MINE", "startDate": "2020-01-01", "endDate": time.strftime("%Y-%m-%d"), "filters": f"video=={vid}",
            "metrics": "shares,averageViewDuration,averageViewPercentage,subscribersGained"}, h).get("rows")
        if r:
            out.update(shares=r[0][0], watch_s=r[0][1], retention=r[0][2] / 100, followers=r[0][3])
    except http.ApiError:
        pass                                          # analytics lag a day or two behind
    return out


def metrics_tiktok(post):
    if not post["external_id"].isdigit():
        return None                                   # drafts and private posts have no public id
    r, _ = http.request("POST", "https://open.tiktokapis.com/v2/video/query/", {"fields": "id,view_count,like_count,comment_count,share_count"},
                        {"Authorization": "Bearer " + token("tiktok")["access_token"]}, body={"filters": {"video_ids": [post["external_id"]]}})
    v = r.get("data", {}).get("videos")
    return v and {"views": v[0]["view_count"], "likes": v[0]["like_count"], "comments": v[0]["comment_count"], "shares": v[0]["share_count"]} or None


def metrics_instagram(post):
    r = http.get(GRAPH + post["external_id"] + "/insights", {"metric": "views,likes,comments,shares,ig_reels_avg_watch_time", "access_token": token("instagram")["access_token"]})
    v = {d["name"]: d["values"][0]["value"] for d in r["data"]}
    w = v.get("ig_reels_avg_watch_time")
    return {**{k: v.get(k) for k in ("views", "likes", "comments", "shares")}, "watch_s": w / 1000 if w is not None else None}


def metrics_facebook(post):
    r = http.get(GRAPH + post["external_id"] + "/video_insights", {"metric": "blue_reels_play_count,post_video_avg_time_watched", "access_token": token("facebook")["access_token"]})
    v = {d["name"]: d["values"][0]["value"] for d in r["data"]}
    w = v.get("post_video_avg_time_watched")
    return {"views": v.get("blue_reels_play_count"), "watch_s": w / 1000 if w is not None else None}


PUBLISH = {"youtube": publish_youtube, "tiktok": publish_tiktok, "instagram": publish_instagram, "facebook": publish_facebook, "export": publish_export}
METRICS = {"youtube": metrics_youtube, "tiktok": metrics_tiktok, "instagram": metrics_instagram, "facebook": metrics_facebook}
