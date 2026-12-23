# Clipper: project state

Read this first when continuing the work. Usage is in README.md.

## Decisions and why
* Parakeet TDT 0.6b v2 (int8, sherpa-onnx) is the default speech model for English: about 10x real time on 4 CPU cores, with word times. Whisper base.en is only the second opinion in QC.
* Whole-video analysis decodes keyframes only. A full 1080p60 decode took over 3 minutes for a 16 minute source. Dense tracking runs on the chosen passage.
* Frames are composed in Python (OpenCV) and piped to FFmpeg: a moving crop with sub-pixel motion is not practical with FFmpeg filters alone.
* A face only counts if the MediaPipe face mesh fits it. The detector alone sees faces in round objects.
* No yt-dlp: downloading from YouTube, Twitch or Kick is against their terms.
* Speaker numbers come from one voice embedding per sentence, not full diarization. They stop clips from ending on someone else's small talk.

## Data (`clipper_data/`, not in git)
`clipper.db` (tables: creators, videos, clips, posts, metrics, jobs, logs, costs, settings), `sources/`, `work/<video>/` (cached analysis, safe to delete), `clips/`, `inbox/`, `credentials/`.

## Tested with real footage
NASA video iss072m261061434 (astronaut Don Pettit, public domain, 1080p60, 16 min).

- Two-person video: camera switched to the other speaker at 20.4 s (true change 20.0 s), no false switches.
- Running server, start to finish: upload, duplicate refused, clip made, hook/style/length edited, re-rendered, approved, exported to the ready-to-post folder.
- YouTube discovery through the public channel feed, no key: 15 new videos listed, none downloaded.

## Not tested against the real service yet
YouTube, Twitch, Kick, TikTok, Instagram and Facebook calls are written from their documentation and tested with stand-ins only. They need keys. Ollama is also untested with a real model, as are the faster-whisper path (non-English speech) and hardware encoders.

## Ideas for later
Chunked TikTok uploads over 64 MB, choosing between several Facebook Pages, second language test, music.
