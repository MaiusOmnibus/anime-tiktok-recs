# Clipper: project state

Read this first when continuing the work. Usage is in README.md.

## Decisions and why
* Parakeet TDT 0.6b v2 (int8, sherpa-onnx) is the default speech model for English: about 10x real time on 4 CPU cores, with word times. Whisper base.en is only the second opinion in QC.
* Whole-video analysis decodes keyframes only. A full 1080p60 decode took over 3 minutes for a 16 minute source. Dense tracking runs on the chosen passage.
* Frames are composed in Python (OpenCV) and piped to FFmpeg: a moving crop with sub-pixel motion is not practical with FFmpeg filters alone.
* A face only counts if the MediaPipe face mesh fits it. The detector alone sees faces in round objects.
* yt-dlp was added at the owner's request, for videos whose owner allows the download (`importers/ytdlp.py`). It never gets around a refusal: no cookies, no sign-in, no imitated browser (so no `curl_cffi`), no proxy. Sites that need one of these stay with the clipping services.
* yt-dlp runs as its own process without Clipper's environment secrets, and only with the extractors of the pasted site, so a link cannot reach other addresses.
* Downloaded originals are temporary (`videos.temp`). `pipeline.release` gives each clip its own few seconds and moves its plan to the new time.
* The import state is saved before and after every step that can cost credits (`importers/__init__.py`), because none of the services offers a key against double orders.
* Services are asked for upright clips without subtitles, so Clipper's editing works on them. A service clip has its own footage file (`clips.source`).
* Speaker numbers come from one voice embedding per sentence, not full diarization. They stop clips from ending on someone else's small talk.

## Hosting (see deploy/README.md)
* Chosen: Modal. Its free monthly credit covers an always-on small container plus bursts to 4 cores, it has HTTPS and permanent volumes. Checked December 2026: Oracle's free server was halved to 2 cores and is often unavailable, Hugging Face needs a paid plan for Docker Spaces, a Hetzner server is about 9 euros a month.
* The Modal client uses gRPC, which Claude's cloud sessions cannot send. That is why a GitHub workflow deploys. The repository is public: never put a secret, address or personal detail in it.
* Video work runs in its own process per job: the idle server stays near 60 to 80 MB, which decides the monthly cost. Quick jobs have their own lane.
* `persist.py` copies the database to the volume after each change; `deploy/modal_app.py` holds a lease so two containers never work at once. A post is only sent after its state is saved.
* Not included online: Ollama. Its small model added little and would multiply the memory cost.

## Windows PC (current choice of the owner: free, no card)
* `Start Clipper.bat` runs `deploy/windows/clipper.ps1`: private Python, FFmpeg and models, no administrator rights except for Microsoft's C++ runtime if it is missing. Downloads are pinned by checksum.
* `serve --host home` lets other devices in only when a password is set.
* `.github/workflows/test-windows.yml` installs it on a clean Windows machine and makes a real clip. The Modal workflow stays available and does nothing without its secrets.

## Data (`clipper_data/`, not in git)
`clipper.db` (tables: creators, videos, clips, posts, metrics, jobs, imports, logs, costs, settings), `sources/`, `work/<video>/` (cached analysis, safe to delete), `clips/`, `inbox/`, `credentials/`.

## Tested with real footage
NASA video iss072m261061434 (astronaut Don Pettit, public domain, 1080p60, 16 min).

- Two-person video: camera switched to the other speaker at 20.4 s (true change 20.0 s), no false switches.
- Running server, start to finish: upload, duplicate refused, clip made, hook/style/length edited, re-rendered, approved, exported to the ready-to-post folder.
- YouTube discovery through the public channel feed, no key: 15 new videos listed, none downloaded.
- Ollama llama3.2:3b: 12 moments rated in 64 s on 4 CPU cores. It gives nearly every clip the same score, so its scores only shift a clip (12 points at most) relative to the pool, and its hooks/titles are used only if every content word was said.
- faster-whisper small on English: 40 s of speech in 8 s. Needs a punctuated prompt, otherwise it can return no punctuation. If Hugging Face's xet host is blocked, set HF_HUB_DISABLE_XET=1.
- Container with 4 cores and 8 GB, driven by an emulated phone: sign-in, 90 MB upload with lost connections and a closed page, playback, edit, download, approve, schedule, post, pause and resume. The server was killed in the middle of a job; a new one with only the volume finished it.

The yt-dlp import ran in the real cloud image on 24 December 2026 (workflow "Test the cloud image"): a public-domain US Navy film from the Internet Archive went from pasted link to finished clip, its original was deleted, and the clip was edited and rendered again afterwards.

## Not tested against the real service yet
yt-dlp with YouTube: title, channel, length, licence and 1080p formats were read from the real site, but no complete YouTube video has been downloaded yet. YouTube asked the GitHub server, and this project's build machine in 2 of 4 tries, to prove that they are not bots. Expect the same on other cloud servers.
Vizard, Klap, Reap and OpusClip: only the refusal of a wrong key was seen on their real servers. Everything after that follows their documentation and was tested with a stand-in. OpusClip documents neither the answer to a new project nor a project status, so that part is the least certain.
YouTube, Twitch, Kick, TikTok, Instagram and Facebook calls are written from their documentation and tested with stand-ins only. They need keys. Hardware encoders and non-English speech are also untested.

## Ideas for later
Chunked TikTok uploads over 64 MB, choosing between several Facebook Pages, second language test, music.
