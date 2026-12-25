# Anime TikTok Recommendation Image Generator

Give it a topic and it researches the anime, checks their details against AniList (and
MyAnimeList via Jikan when that is reachable), collects real episode screenshots and picks
the best two for each show. It then renders 1080×1440 images, writes the TikTok caption
and hashtags, and stages everything for Google Drive.

```bash
pip install -r requirements.txt          # plus ffmpeg for local video sources
python -m anime_tiktok topic "5 underrated isekai anime"
python -m anime_tiktok topic "3 anime like Sonny Boy"
python -m anime_tiktok topic "4 best 90s mecha anime"
python -m anime_tiktok titles "Sonny Boy" "Odd Taxi" --topic "2 mind-bending anime"
python -m anime_tiktok history
python -m anime_tiktok mark-posted "2026-12-19 - 5 underrated isekai anime"
```

## Four media types, one pipeline

Anime, manga, manhwa and manhua share the same selection, checks, slides, captions, history and Drive layout.
```bash
python -m anime_tiktok auto                                   # rotation picks everything
python -m anime_tiktok auto --media manhwa --category regression
python -m anime_tiktok auto --media mixed                     # several types in one post
```

| Module | Does |
|---|---|
| `media.py` | The four types, how popular "popular" is for each, and title wording |
| `categories.py` | Categories, the rules a series must pass, questions for the closing slide |
| `autopilot.py` | Rotation, research checks, choosing series, titles |
| `screenshots.py` / `comics.py` | Art for anime (episode stills) / comics (official cover and banner) |
| `compose.py` | Every slide: series cards, opening, closing |
| `bundle.py` | Packs a post for the dashboard |
| `dashboard/index.html` | The dashboard page (a private Claude artifact) |

* AniList files all comics as "manga" and tells them apart by country: Japan, South Korea, China.
* Media types follow the dashboard's mix (25% each by default) and never repeat back to back; every 8th post is mixed.
* A comic needs an official English title, 10 or more chapters (or still running), and usable cover art. AniList has no
  chapter count for running series, so the number shown ("Ongoing • 386+ Chapters") is the newest chapter that at least
  3 up-to-date AniList readers agree on. Running series without such agreement are skipped.
* A manga and its anime count as the same series, so one never follows the other into a later post.
* Each post has an opening slide, 5 series, a closing question, and 2 spare slides for swapping on the dashboard.
* Settings from the dashboard come in with `--settings FILE`; `settings.py` holds the defaults.

## Automatic category rotation

```bash
python -m anime_tiktok plan      # what comes next, with a shortlist
python -m anime_tiktok auto      # build it, no input needed
```

* The regular categories (`anime_tiktok/categories.py`) take turns. The one used is picked at random from the
  5 unused for longest, and two similar categories never follow each other.
* Every 5th post is special: a theme ("5 Anime Where the Villain Is Right") or a new category found
  from tags that are unusually common among trending anime.
* Each post mixes trending, popular and lesser-known shows. Every anime must pass its category's rules
  (genre, tag strength, year, score, popularity, no sequel) on AniList.
* Claims a database can't prove, such as "gets better every episode", need researched picks with sources
  (`auto --research FILE`, see DAILY_RUN.md). Without them, those categories are skipped, not guessed.
* The rotation is read from `data/history.json`, which now also stores each entry's `category`. Anime
  in the history are never used again.

## Characters, hidden details, manga vs anime, explained, similar series

28 more formats, as 1080×1920 slides, in rotation with the recommendations.
```bash
python -m anime_tiktok features plan  --db FILE               # what comes next, with ideas
python -m anime_tiktok features check script.json --db FILE   # refuses what its sources don't support
python -m anime_tiktok features build script.json --db FILE
python -m unittest tests.test_features
```
| Module | Does |
|---|---|
| `formats.py` | The formats: group, layout, and whether they state facts or opinions |
| `features.py` | Rotation, ideas, checks, repeats |
| `feature_slides.py`, `features_build.py` | Layouts, pictures, captions, records |

Formats take turns within a category, across media types,
popular/underrated/trending and old/new series. A series rests 14 days, and the same format on it 120. Similar-series picks go into the shared history,
so nothing is recommended twice. The scheduled run follows `FEATURES.md`.

### What gets posted: `priorities.py`
`targets` (dashboard) shares out a rolling seven days: recommendations 45% (a third of them similar series), news 20%, characters 10%, explained 10%, hidden
details 10%, manga vs anime 5%. The category furthest behind comes next. News takes slots from the daily total, unused news room goes to the others, and
major breaking news may go over its share. Once a week the targets move towards what performs better on Buffer's numbers, by about a quarter at most at a
time, never below half of the owner's own target (or 3%) or more than 15 points above it. It needs 20 measured posts over 14 days first. Headline styles and opening
pictures rotate and are measured the same way.

## News

Anime, manga, manhwa and manhua news as 1080×1920 slides, next to the recommendations and without touching them.
```bash
python -m anime_tiktok news scan  --db FILE               # leads from news feeds and AniList
python -m anime_tiktok news check stories.json --db FILE  # refuses anything its sources don't support
python -m anime_tiktok news build --db FILE               # makes the post that is due, if any
python -m unittest tests.test_news
```
| Module | Does |
|---|---|
| `news_sources.py` | Trusted outlets and official sites, feeds, article dates |
| `news.py` | Checks, duplicates, importance, what is due |
| `news_slides.py` | The slides |
| `news_build.py` | Slides, caption and records for the existing video, bundle, Drive and Buffer steps |

A story needs an official page, two reliable outlets, or one that AniList agrees with. Every number, month, season and
release date must appear in the evidence; the picture comes from the same AniList entry. Rumors are off by default and always
labelled. Covered stories live in the dashboard's `news` collection. The scheduled run follows `NEWS_RUN.md`.

## What happens for a topic

1. **Parse the topic**: count, mode (underrated / popular / best / recent / "like X"),
   AniList genres and tags (isekai, time loop, cyberpunk…), and decades or years.
2. **Research** with AniList filters. Underrated means a score of at least 68 and
   popularity under 70k. Tags must have a rank of at least 75, so the topic is central to
   the show and not incidental. The pipeline skips sequels, movies, OVAs, adult titles,
   shows with fewer than 4 episodes, any anime or franchise already in `data/history.json`,
   and shows without at least 10 screenshot candidates. Results are sorted by tag
   relevance plus score.
3. **Verify** the English title, released episode count (for an airing show, the episodes
   aired so far), most prominent genres, year and status. The episode count is for that single
   AniList entry, so sequels and spin-offs are never added to it. Jikan/MAL is a
   cross-check, and any mismatch is written to the info JSON as a warning.
4. **Collect at least 10 candidates**:
   * `local_videos/<AniList id or title>/*.mkv|mp4…`: video you own or are allowed to use.
     FFmpeg samples frames from the middle 65% of each episode, skipping the opening and
     ending. This gives native-resolution stills and is the best-quality option.
   * Official episode thumbnails published by Crunchyroll, as linked from AniList's
     `streamingEpisodes` and MAL's episode list. These are real frames from the episodes,
     not posters, key art, manga panels, fan art or AI images. Provenance is the
     verification: each URL is listed under that exact AniList/MAL id.
5. **Analyse and select**:
   * Rejects frames that are too dark (title cards), flat (transitions), blurry, have
     burned-in subtitles, or are letterboxed.
   * Spoiler guard: nothing from the final 25% of the series.
   * Removes near-duplicate scenes with a perceptual hash.
   * Scores sharpness, colour, contrast, exposure, detected character faces (anime face
     cascade) and an early-episode bias.
   * Chooses the best pair and order so that no character's eyes sit under the title text.
6. **Render**:
   * Each still is cropped to exactly 1080×720 without stretching. The crop window follows
     detected faces, or visual saliency when there are none, and black bars are removed.
   * Low-resolution sources are upscaled with Lanczos plus a light unsharp mask.
   * The title uses Anton (SIL OFL), uppercase white with a black outline and soft shadow,
     centred on the seam. It auto-shrinks and wraps to 2–3 balanced lines for long titles.
   * `N EPISODES • GENRE / GENRE` goes underneath.
7. **Caption**: a hook, a numbered list using only verified data, a call to action, and up
   to 18 hashtags.
8. **Drive**: everything is written to `output/Anime TikTok Content/…`, which mirrors the
   Drive layout, then uploaded and checked by md5.

## Drive layout

```
Anime TikTok Content/
  Finished Images/<date - topic>/01_Sonny_Boy_12_Episodes_SciFi.png …
  Original Screenshots/<date - topic>/<Title>/selected_*.jpg, sources.json, candidates/
  Reference Templates/layout_template.png
  Anime Information/<date - topic>/<Title>.json, caption.txt, project.json
  Ready to Post/<date - topic>/ images + caption.txt
  Already Posted/            ← `mark-posted` moves the project folder here
```

`sources.json` records, for each selected screenshot, the source URL, episode, which
database listed it, its score, and a permission note. It also lists every candidate with
the reason it was rejected.

## Google Drive backends (`--backend` or `ANIME_TIKTOK_DRIVE_BACKEND`)

| backend    | setup |
|------------|-------|
| `api`      | Create an OAuth client of type "Desktop app" in Google Cloud Console with the Drive API enabled. Save it as `credentials/client_secret.json`, then run `python -m anime_tiktok drive-auth` and follow the two steps. The scope is `drive.file`, so the tool only sees files it created. A `credentials/service_account.json` also works. |
| `local`    | Install Google Drive for desktop and set `ANIME_TIKTOK_DRIVE_SYNC_DIR="/path/to/My Drive"`. |
| `manifest` | Default. Writes `upload_manifest.json` (files, target folders, md5 and sha256) so an assistant with an authorised Google Drive connector can do the upload. |

## Copyright and site rules

* Only database APIs (AniList GraphQL, Jikan) and the image URLs they return are fetched.
  Streaming pages are never scraped. Requests are rate-limited (AniList at most 75/min,
  Jikan at most 1/s), with retries and backoff.
* Screenshots stay the property of their rights holders. The images are meant for
  commentary or recommendation use, so review the permission note in `sources.json`
  before any monetised use.
* Fonts and models: Anton (SIL Open Font License), lbpcascade_animeface (MIT, nagadomi).

## Known limits

* Crunchyroll thumbnails are 640×360, so each half is upscaled about 2×. For crisper
  output, put licensed episode files in `local_videos/`; they are used first.
* Anime with no streaming thumbnails on AniList (and no local video) are skipped in topic
  mode. Adding local video makes them eligible.
* Genres shown: up to 3 per anime, most prominent first. AniList lists genres
  alphabetically, so prominence comes from its tag ranks (e.g. a strong "Slapstick" tag
  counts for Comedy). A genre needs a matching tag ranked 70 or more; if fewer than 2
  qualify, the next listed genre fills in. The topic's genre always comes first.

## Daily automation
See [DAILY_RUN.md](DAILY_RUN.md) for the steps the daily scheduled task follows.
