# Other formats: characters, hidden details, manga vs anime, explained, similar series

`DAILY_RUN.md` step 4 sends you here when the next automatic post, or a request, uses one of these formats. They share its storage,
dashboard and queueing steps. The formats and what each one needs are in `anime_tiktok/formats.py`.

**Always**
- Never invent facts, quotes or links. Quote only words you saw on the page itself, never a search tool's summary.
- When sources disagree about something, leave it out.
- Facts and opinions stay apart. The code labels each slide.
- The owner doesn't want: characters ranked against each other, character backstories, villain spotlights, one character's abilities, transformations or development, or fan theories. Don't work them into another format.
- Say what the post spoils. Put nothing beyond that in it, and no spoilers in the title or hook.
- Never copy sentences: write short, plain text of your own.
- No comic pages, fan art or paywalled images. The code only uses AniList's covers, banners, portraits and official stills.

## a. Plan
`db_list` `features` with `as_file: true` (all pages into `output/features_db.txt`; an empty file if there are none). If it can't be read, make a
recommendation instead.
```bash
python -m anime_tiktok features plan --db output/features_db.txt --posts output/posts_db.txt --settings output/settings.json [--format feature:character-facts] [--media manhwa]
```
Before planning a second post in the same run, `db_list` `posts` and `features` into those files again, so the first one counts.
- `"make": "recommendation"`: go back to `DAILY_RUN.md` step 4, and keep its `look`.
- `"make": "feature"`: it gives the format, media type, `guide`, an `angle` (reach and era), series that fit it with their characters' ids, and
  what to avoid. Pick a series from `ideas`, or a better one you found that fits the angle. The example title is only an example: find your
  own topic, look at what people are discussing now, and don't copy `recent_posts`.
- `look` is what to try this time: write the title in the `headline` style if it sounds natural. The code uses the `visual`.

## b. Research and write `output/script.json`
```json
{"format": "power-explained", "title": "Nen Explained in 60 Seconds", "media": "anime", "hook": "6 types. Which one are you?",
 "spoilers": "Hunter x Hunter, character abilities", "subject": {"series": "Hunter x Hunter (2011)", "anilist_id": 11061},
 "slides": [{"heading": "Enhancement", "text": "Boosts your natural abilities.", "character_id": 30,
             "sources": [{"url": "https://anilist.co/character/30", "quote": "He is also from the enhancement nen group."}]}]}
```
Title up to 60 characters, hook 90. `spoilers` is `"none"` or what the post covers. What `slides` holds depends on `shape`:

| shape | slides | each slide |
|---|---|---|
| points | 3 to 7 | `heading` (48), `text` (230), optional `character_id` or `anilist_id` for the picture. A post about one character needs its `character_id` on at least one slide, and then shows that character on all |
| cast | 4 to 7, in no order | `name`, `character_id`, `text` (170): what makes the character good. Never places, "best" or "strongest" |
| versus | 2 to 5 | `heading`, `left`, `right` (110 each). Also top-level `left` and `right`: `{"name", "anilist_id"}`; left is the comic, right the anime |
| picks | 5 | `title`, `anilist_id`, `year`, `media`, `reason` (170), 2 `sources`. At least 2 lesser known; none from `already_recommended` |

- **fact** formats: every slide needs AniList's own text, an official or news page, or two different reference sites (Fandom, Wikipedia, CBR,
  Screen Rant and others in `features.py`).
- **opinion** formats: numbers still need a source.
- MyAnimeList pages may be quoted from search results, never opened or downloaded from.
- `where-to-read`: two sources must name the same chapter.

## c. Check and build
```bash
python -m anime_tiktok features check output/script.json --db output/features_db.txt --settings output/settings.json
python -m anime_tiktok features build output/script.json --db output/features_db.txt --settings output/settings.json [--requested]
python -m anime_tiktok short "<project>"
```
Fix real mistakes and try again, at most 3 times. Never bend a quote or a claim to pass. If it still fails, plan again with
`--skip <its priority>` for the next category in line, rather than making a weak post. Use `--requested` for a request, so it doesn't count in the rotation.

**Look at every slide**: the right characters, readable text, nothing cut off, suitable for a general audience, labels in place, no spoilers on the
opening slide, and each fact matching its quote in `project.json`. Portraits are of the right person but may show a later look: check that against
`spoilers`.

## d. Save and queue
Follow `DAILY_RUN.md` steps 5 to 8. An automatic post gets `"auto": true`. Alt text is `"<slide title> slide"`. Also save the `save_after_upload` files with
`db_write_files`. Save the history to Drive (step 6) only if `history_changed` is true.
