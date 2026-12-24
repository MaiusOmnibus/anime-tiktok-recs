# Clipper

Turns long videos you have the right to reuse into vertical clips, checks them, and publishes the ones you approve.
Everything runs on your own computer with free, open-source software. It is separate from the `anime_tiktok` tool in this repository.

## Start

```bash
sudo apt-get install -y ffmpeg libegl1 libgles2      # macOS: brew install ffmpeg
python3 -m venv .venv && . .venv/bin/activate
pip install -r clipper/requirements.txt
python -m clipper serve                              # dashboard: http://127.0.0.1:8420
```

The first run downloads about 1 GB of speech and face models into `~/.cache/clipper/models`.
The built dashboard is included. To change it: `cd clipper/web && npm install && npm run build`.

Without the dashboard:

```bash
python -m clipper import talk.mp4 --title "My talk" --rights owned
python -m clipper clip 1
python -m clipper list
```

## On a Windows PC

Double-click `Start Clipper.bat`. Details, and how to reach it from a phone: `deploy/windows/README.md`.

## From your phone

`deploy/README.md` puts the same dashboard online with a password, so it works without a computer. It can be added to the home screen as an app.

* **Home:** start, pause and resume automation, progress of every job, stop and retry.
* **Uploads** go in pieces. After a lost connection or a locked phone, choose the same file again and it carries on.
* **Links:** paste any video link on the Home page, or on Android share it from the YouTube app to the installed Clipper app. See *Video links* below.
* While automation is paused, only what you start yourself runs. Posts missed during a pause get new times.
* Temporary files are deleted after every job. Deleting rejected clips and old footage can be set under Settings.

## Video links
Paste a link, choose why you may reuse the video, press **Make clips**. Clipper says beforehand which way it will use:

| Link | Way | Cost |
| --- | --- | --- |
| Google Drive, Dropbox, direct file link | Clipper fetches the original file and does everything itself | free |
| Clip of your own Twitch channel | Twitch's official download endpoint, after signing in with Twitch in Settings | free |
| YouTube, Twitch, X, Loom, Rumble, LinkedIn, Internet Archive | yt-dlp fetches the original, when its owner allows that | free |
| The same, and Vimeo, TikTok, Facebook, Instagram… | a clipping service that you have an account with | see below |

### yt-dlp
* You confirm for every link, or once for a tracked creator, that the owner allows the download. YouTube's terms forbid it without permission.
* It takes the best picture up to 1080p and the best sound and joins them. The original is deleted after clipping. Each clip keeps its own few seconds, so it can still be edited, and *Find more* fetches the video again.
* **It uses no cookies, no sign-in, no imitated browser and no proxy.** Private, members-only, age-checked, region-locked and copy-protected videos are refused. So are live streams, more than 4 hours and more than 8 GB. *Creative Commons* is checked against what YouTube says about the video.
* YouTube sometimes asks servers to "confirm you're not a bot". That counts as a no: the reason is shown with the other ways, and the automation leaves the site alone for 6 hours.
* A lost connection is tried 3 times. A download without any progress for 3 minutes is ended.
* New releases of yt-dlp come from PyPI once a day, and right after an error that may need one. They are used after their checksum matched and they started once.
* Creators, *Auto download*: videos published after you added the creator come in by themselves while the automation runs, one at a time and at most 5 a day.

### Clipping services
A service opens the link and returns finished moments, upright and
without subtitles where it allows that. Clipper adds its own subtitles, hook, sound and checks, and the clips land on the same review page.

| Service | API access (checked December 2026) |
| --- | --- |
| [Vizard](https://vizard.ai/api/docs/clipping.md) | every plan, the free one included: 60 credits a month, 1 credit per minute, watermark, 720p |
| [Klap](https://docs.klap.app) | pay per use: $0.44 per video and $0.80 per finished clip. A card is needed for a key |
| [Reap](https://docs.reap.video) | paid plans only, from $9.99 a month when paid yearly |
| [OpusClip](https://help.opus.pro/api-reference/overview) | Pro (Beta), Max and Business plans. 1 credit per minute, at least 10 per video |

* Connect a service under Settings, Clipping services. The key is checked with a request that costs nothing.
* A service is only used when you press the button. Klap also needs a tick for the exact highest price, and its cost counts towards the monthly limit.
* A link is never sent twice on its own. When the answer got lost, Clipper says so and leaves the decision to you.
* When something fails, the reason is shown together with the other ways: another service, upload, Drive or Dropbox, or the site's own download page for your videos.
* A watermark of a free plan stays in the picture. Clipper does not crop or cover it on purpose.
* OpusClip burns subtitles into its clips unless your brand template turns them off. Clipper then leaves its own out.

A new service is one file in `importers/` with `submit` and `poll`; `importers/service.py` describes the interface.

## How a clip is made

1. **Import** (`pipeline.py`): records the reuse right, refuses files or footage already seen.
2. **Transcribe** (`transcribe.py`): word timings from Parakeet (English) or faster-whisper (other languages, NVIDIA GPUs).
3. **Analyse** (`analyze.py`): loudness, laughter and applause, who is speaking, faces, smiles, scene cuts.
4. **Choose** (`highlights.py`): every run of whole sentences of the right length gets a score from 0 to 100. Parts: hook, stand-alone sense,
   emotion, payoff, interest, pacing, picture, and audience signals when a platform provides them. A clip that needs the full video loses points overall.
   If Ollama is running, a local model adds its own rating and writes the hook and title.
5. **Edit** (`edit.py`): removes pauses (never laughter) and "um", follows the speaker, plans zooms and subtitle cards. The result is a JSON plan stored with the clip.
6. **Render** (`render.py`): 1080x1920, 30 fps, H.264, about -14 LUFS. Uses NVENC, VideoToolbox or Quick Sync when they work.
7. **Check** (`qc.py`): rights, format, length, black or frozen picture, dead air, loudness, subtitle timing and accuracy (the finished file is
   transcribed again, also by a second model), face framing, context, score, duplicates. Correctable problems are fixed and rendered once more.

Layouts: one person, several people with cuts to whoever speaks, streamer (face camera above, game below), and full picture on a blurred background.
Styles: `bold`, `clean`, `hype`, chosen per clip in `styles.py`.

## Rights and platform rules

* No footage is processed or published without a recorded right to reuse it. This is checked again right before each post.
* Finding a video on YouTube, Twitch or Kick never downloads it. Their terms do not allow that. Put the file in `clipper_data/inbox`, upload it in the
  dashboard, or import a direct link to a file (archive.org, Wikimedia Commons). Naming a file after the video's id attaches it to that video.
* An inbox file can have a `name.json` beside it: `{"title": "", "rights": "permission", "note": "email of 3 May", "credit": "Name"}`.

| Source | Needs | What it gives |
|---|---|---|
| YouTube | API key (without one: channel id only) | new uploads, trending, moments mentioned in comments |
| Twitch | client id and secret | past streams, biggest live streams, moments viewers clipped |
| Kick | client id and secret | live streams only; Kick's public API has no past videos |

| Publishing | Limits set by the platform |
|---|---|
| YouTube Shorts | Google may keep uploads private until your API project passes its audit |
| TikTok | Default: a draft in your TikTok inbox. Direct posts stay private until TikTok audits the app |
| Instagram Reels | Professional account linked to a Facebook Page. No private posts, so privacy must be set to public |
| Facebook Reels | A Page, not a profile. "Only me" creates a draft |
| Ready-to-post folder | Works without any account. Point it at a Google Drive synced folder for cloud storage |

Add keys under Settings, Accounts. The redirect address for each app is `http://127.0.0.1:8420/oauth/callback`.

## Safety of posting

* Approval mode is on by default. It can only be turned off after you have approved 3 clips yourself.
* If a connection fails after a post may have gone out, the post is marked "Check platform" and never retried by itself, so nothing is posted twice.
* The dashboard only answers this computer. Keys are in `clipper_data/credentials`, readable only by you.

## Learning

After 8 posts have been online for 48 hours, `learn.py` compares results within each platform and gently shifts the score weights, style, length and
posting hours. With 8 posts it uses about a fifth of what the numbers suggest, with 30 posts half. A setting you changed by hand always wins. It can be undone under Results.

## Tests

`python -m pytest tests_clipper`
