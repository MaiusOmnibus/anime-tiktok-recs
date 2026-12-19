# Daily run: 5 underrated anime → Drive → Buffer (TikTok)

A scheduled task runs this once a day in a fresh cloud session. Follow the steps in order.
If a step fails, stop the later steps that depend on it and report what failed.
Never invent anime data or post an image that failed a check.

## 0. Setup
```bash
cd <repo checkout>
pip install -q -r requirements.txt
sudo apt-get install -y -q ffmpeg >/dev/null 2>&1 || true   # only needed for local videos
```

## 1. Generate
```bash
python -m anime_tiktok topic "5 underrated anime"
```
- This reads `data/history.json` and skips every anime (and franchise) already used.
- Output is staged under `output/Anime TikTok Content/<Subfolder>/<YYYY-MM-DD> - 5 underrated anime/`.
- Look at each of the 5 finished PNGs in `Finished Images/<project>/` before going on.
  Each must have 2 clear screenshots, a readable title on the seam, and no face hidden under the text.
  If one is clearly broken, delete that project's history entries and rerun step 1 once.

## 2. Upload to Google Drive (Google Drive connector)
Folder IDs are in `data/drive_folders.json`. For each of these subfolders, create a child folder
named `<project>` (mimeType `application/vnd.google-apps.folder`) under the matching parent, then
upload every file in the local staging folder of the same name:
- Finished Images (PNGs)
- Ready to Post (JPEGs + caption.txt)
- Anime Information (the JSON files + caption.txt)
- Original Screenshots (one sub-folder per anime: create it and upload its files)

Upload with `create_file`, using `disableConversionToGoogleType: true` and
`base64Content: "sha256:<sha256 hex>:<absolute path>"` (get the hex with `sha256sum`).
Then replace `history.json` in Anime Information (file id `1Qul6vTXGp58nZOpCj8laWsCTIiBvriu1`)
with the new `data/history.json` using `update_file`, if the connector allows it. Otherwise upload a new copy.

## 3. Queue the TikTok post in Buffer (Buffer connector)
- Organization `6b262d37b2aa8e092f327a8c`, TikTok channel `6b262dccb77058c0401fb3ec` (maiuslearns).
- For each of the 5 JPEGs in `Ready to Post/<project>/`, in filename order 01 to 05:
  1. Call `upload_asset` with `file: {name, size}` (size from `stat -c %s`).
  2. `curl --fail-with-body -X PUT --data-binary "@<path>" "<upload.url>"`
- Call `create_post` with:
  - `channelId` 6b262dccb77058c0401fb3ec, `schedulingType: "automatic"`, `mode: "addToQueue"`
    (never shareNow, which fails for this channel)
  - `text`: the full contents of `caption.txt`
  - `assets`: the 5 images in order, each `{image: {id, metadata: {altText: "<anime title> recommendation card"}}}`
  - `metadata.tiktok`: `{title: <caption's first line, at most 90 chars>, isAiGenerated: false}`
- If Buffer refuses because the queue is full (free plan: 10 scheduled posts), do not delete anything.
  Report it, and leave the post in Drive's Ready to Post folder.
- Record the returned post id and its dueAt.

## 4. Save history back to GitHub
```bash
git add data/history.json
git commit -m "History: <project>"
git push origin main
```
This step matters most: without it, the next day may repeat the same anime.

## 5. Report
In a few lines: the 5 titles (episodes, genre, year), the Drive folder link, the Buffer post id
and scheduled time, and anything that failed or was skipped.
