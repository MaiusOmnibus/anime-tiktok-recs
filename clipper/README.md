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
* **Links:** direct files, Google Drive and Dropbox share links are downloaded. YouTube, Twitch and Kick links are listed, and you attach the original file.
* While automation is paused, only what you start yourself runs. Posts missed during a pause get new times.
* Temporary files are deleted after every job. Deleting rejected clips and old footage can be set under Settings.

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
