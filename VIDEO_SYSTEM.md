# Anime commentary videos (`anime_video`)

    pip install -r requirements.txt            # plus system ffmpeg
    python -m anime_video.setup_models         # voice model, about 330 MB, once
    python -m anime_video render data/video/plans/<plan>.json [--draft]

An edit plan (script, shots, sources) goes in. A 1080x1920 MP4 and `report.json` come out in `output/videos/<id>/`.
Plan format: see `render.py`. `--draft` renders faster.

* `data/video/sources.json`: every footage source with its licence, evidence and restrictions. Rendering refuses
  a source without a recorded licence that allows editing and commercial reposting (NC and ND licences are refused).
* `footage/` is not in git. Download each file from its `download_url` and compare `sha1`.
* `tts.py` narration and word timing, `reframe.py` vertical crop and face tracking, `captions.py`, `render.py`
  edit and audio mix, `qc.py` checks on the finished file.

Not built yet: automatic topic and footage discovery, script generation, Drive upload for videos, scheduling,
publishing, analytics, natural-language commands. `qc.similarity` exists but nothing calls it yet.
