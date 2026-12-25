"""The recommendation categories: what each one is called, and what an anime
must have on AniList to count as a genuine fit.

kind      core   the regular rotation
          theme  occasional themed posts
          trend  found automatically from what is trending (see autopilot.py)
research  True when the database can't prove the claim ("the villain is right").
          These only run with researched, sourced picks. They are never guessed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import formats, info as info_mod, media as media_mod

ANY = ("anime", "manga", "manhwa", "manhua")
COMICS = media_mod.COMICS


@dataclass
class Category:
    key: str
    titles: list[str]                    # {n} count, {year}, {seed}
    kind: str = "core"
    research: bool = False
    genres: list[str] = field(default_factory=list)   # must have all of these
    genre_rank: int = 0                  # how central the genre must be (AniList tag rank)
    tags: list[str] = field(default_factory=list)     # must have `tags_needed` of these
    tag_rank: int = 75
    tags_needed: int = 1
    year_from: int | None = None
    year_to: int | None = None
    pop_min: int = 3000
    pop_max: int | None = None
    min_score: int = 70
    no_sequel: bool = False
    open_source: bool = False            # the manga or novel must still be running, unless research says otherwise
    special: str | None = None           # "year" | "similar"
    group: str = ""                      # two posts in a row never share a group
    hashtags: list[str] = field(default_factory=list)
    media: tuple = ANY                   # which media types it makes sense for
    words: str = ""                      # the AniList synopsis must match this pattern
    status: str | None = None            # FINISHED or RELEASING
    no_anime: bool = False               # a comic with no anime, released or announced
    question: str = ""                   # for the closing slide and the caption
    guide: str = ""                      # what the researcher must confirm

    def misfit(self, m: dict, researched: bool = False) -> str | None:
        """Why this anime does not belong in the category, or None if it does."""
        for g in self.genres:
            if g not in (m.get("genres") or []):
                return f"not listed as {g}"
            tags = m.get("tags") or []
            rank = info_mod.genre_rank(g, tags)
            if g == "Action":           # plenty of action shows are only tagged with their kind of fighting
                rank = max([rank] + [t.get("rank") or 0 for t in tags if t["name"] in FIGHTING])
            if self.genre_rank and rank < self.genre_rank:
                return f"{g} is not central to it"
        if self.tags:
            ranks = {t["name"]: t.get("rank") or 0 for t in m.get("tags") or []}
            if sum(ranks.get(t, 0) >= self.tag_rank for t in self.tags) < self.tags_needed:
                return f"lacks a strong tag from {', '.join(self.tags)}"
        year = release_year(m)
        if self.year_from and (not year or year < self.year_from):
            return f"released {year}, before {self.year_from}"
        if self.year_to and (not year or year > self.year_to):
            return f"released {year}, after {self.year_to}"
        kind = media_mod.of(m)
        if kind.key not in self.media:
            return f"the category is not for {kind.noun.lower()}"
        pop, (low, high), least = m.get("popularity") or 0, self.reach(kind), self.score_for(kind)
        if pop < low:
            return f"popularity {pop} is under {low}"
        if high and pop > high:
            return f"popularity {pop} is over {high}, too well known"
        if (m.get("averageScore") or 0) < least:
            return f"score {m.get('averageScore')} is under {least}"
        if self.words and not re.search(self.words, m.get("description") or "", re.I):
            return "its synopsis does not mention it"
        if self.status and m["status"] != self.status:
            return f"its status is {m['status']}"
        if self.status == "FINISHED" and any(
                e["relationType"] == "SEQUEL" and e["node"]["type"] == m.get("type", "ANIME")
                and e["node"].get("status") != "FINISHED" for e in (m.get("relations") or {}).get("edges", [])):
            return "a continuation is running or announced"
        edges = (m.get("relations") or {}).get("edges", [])
        if self.no_anime and any(e["node"]["type"] == "ANIME" and e["relationType"] not in ("CHARACTER", "OTHER")
                                 for e in edges):
            return "it already has an anime, or one is announced"
        if self.open_source and not researched and not any(
                e["relationType"] == "SOURCE" and e["node"].get("status") in ("RELEASING", "HIATUS")
                for e in (m.get("relations") or {}).get("edges", [])):
            return "its source story has ended, so there may be nothing left to adapt"
        if self.no_sequel:
            if m["status"] != "FINISHED":
                return "still airing"
            if any(e["relationType"] == "SEQUEL" and e["node"]["type"] == "ANIME"
                   for e in (m.get("relations") or {}).get("edges", [])):
                return "already has a sequel, or one is announced"
        return None


    def reach(self, kind) -> tuple[int, int | None]:
        """The popularity range, scaled to how many readers or viewers this media type has."""
        scale = kind.known / media_mod.ANIME.known
        low = max(kind.floor, round(self.pop_min * scale)) if self.pop_min > 3000 else kind.floor
        return low, round(self.pop_max * scale) if self.pop_max else None

    def score_for(self, kind) -> int:
        return self.min_score + kind.score_shift


FIGHTING = {"Super Power", "Swordplay", "Martial Arts", "Guns", "War", "Superhero", "Battle Royale"}


def release_year(m: dict) -> int | None:
    return m.get("seasonYear") or (m.get("startDate") or {}).get("year")


REGRESSION = (r"regress|return(s|ed|ing)? (back )?(to|in) (the past|time|his|her|their|when)|back in time|second chance|"
              r"(goes|went|sent|travels?|transported) back|years (earlier|ago|in the past|before)|turn(s|ed)? back time|"
              r"wakes? up .{0,40}(years|past|younger)")
DARK = ["Tragedy", "Gore", "Torture", "Suicide", "Body Horror", "Cannibalism", "Human Experimentation",
        "Slavery", "Death Game"]
C = Category

CORE = [
    C("new-gen", ["New Gen Anime You Need to Watch", "{n} Best New Gen Anime", "{n} New Gen Anime Already Worth the Hype",
                  "{n} Modern Anime You Can't Skip"], question="Which new gen one is your favourite?",
      year_from=2020, min_score=75, group="era", hashtags=["newgenanime"]),
    C("old-gen", ["Old Gen Anime That Still Hold Up", "{n} Best Old Gen Anime", "{n} Old Gen Anime That Still Hit Today",
                  "{n} Classic Anime Worth Going Back For"], question="Which classic still holds up best?",
      year_to=2009, min_score=74, group="era", hashtags=["oldgenanime", "classicanime"]),
    C("underrated", ["Underrated Anime Worth a Chance", "{n} Underrated Anime", "{n} Underrated Anime You Need to Try",
                     "{n} Anime That Deserve Way More Love"], question="Which one deserves more love?",
      pop_max=70000, min_score=69, group="gems", hashtags=["underratedanime"]),
    C("hidden-gem", ["Hidden Gem Anime Nobody Talks About", "{n} Hidden Gem Anime", "{n} Hidden Gem Anime You Probably Missed",
                     "{n} Anime Almost Nobody Talks About"], question="How many of these did you know?",
      pop_max=30000, min_score=70, group="gems", hashtags=["hiddengems"]),
    C("action", ["{n} Best Action Anime", "{n} Action Anime Worth Binging"], question="Which one has the best fights?",
      genres=["Action"], genre_rank=60, min_score=74, group="action", hashtags=["actionanime"]),
    C("romance", ["{n} Best Romance Anime", "{n} Romance Anime Worth Falling For"], question="Which couple is your favourite?",
      genres=["Romance"], genre_rank=75, min_score=73, group="romance", hashtags=["romanceanime"]),
    C("isekai", ["{n} Best Isekai Anime", "{n} Isekai Anime Actually Worth Watching"], question="Which world would you live in?",
      tags=["Isekai"], tag_rank=80, group="fantasy", hashtags=["isekai", "isekaianime"]),
    C("fantasy", ["{n} Best Fantasy Anime", "{n} Fantasy Anime to Get Lost In"], question="Which world would you live in?",
      genres=["Fantasy"], genre_rank=70, min_score=74, group="fantasy", hashtags=["fantasyanime"]),
    C("psychological", ["{n} Best Psychological Anime", "{n} Anime That Mess With Your Head"], question="Which one messed with you the most?",
      genres=["Psychological"], min_score=74, tag_rank=70,
      tags=["Philosophy", "Memory Manipulation", "Dissociative Identities", "Death Game", "Tragedy", "Suicide",
            "Denpa", "Brainwashing", "Time Loop", "Anti-Hero"], group="dark", hashtags=["psychologicalanime"]),
    C("horror", ["{n} Best Horror Anime", "{n} Horror Anime to Watch With the Lights On"], question="Which one scared you the most?",
      genres=["Horror"], min_score=68, group="dark", hashtags=["horroranime"]),
    C("sports", ["{n} Best Sports Anime", "{n} Sports Anime That Get You Hyped"], question="Which team would you join?",
      genres=["Sports"], genre_rank=75, min_score=72, group="sports", hashtags=["sportsanime"]),
    C("adventure", ["{n} Best Adventure Anime", "{n} Adventure Anime Worth the Journey"], question="Which journey would you go on?",
      genres=["Adventure"], genre_rank=60, min_score=73, group="fantasy", hashtags=["adventureanime"]),
    C("comedy", ["{n} Best Comedy Anime", "{n} Anime That Will Actually Make You Laugh"], question="Which one made you laugh the most?",
      genres=["Comedy"], genre_rank=75, min_score=74, group="comedy", hashtags=["comedyanime", "funnyanime"]),
    C("overpowered-mc", ["{n} Best Anime With Overpowered Main Characters",
                         "{n} Anime Where the MC Is Way Too Strong"], question="Who is the strongest?",
      research=True, genres=["Action"], group="action", hashtags=["opmc", "overpoweredmc"],
      guide="The main character clearly outclasses nearly everyone for most of the show."),
    C("revenge", ["{n} Best Anime With Revenge Stories", "{n} Anime Where Revenge Is Everything"], question="Whose revenge was the most satisfying?",
      tags=["Revenge"], tag_rank=85, group="dark", hashtags=["revengeanime"]),
    C("power-systems", ["Anime With the Best Power Systems", "{n} Best Anime With Unique Power Systems", "{n} Anime With Genius Power Systems"], question="Which power would you pick?",
      research=True, tags=["Super Power", "Magic", "Alchemy", "Cultivation", "Exorcism", "Curses", "Swordplay",
                           "Martial Arts", "Proxy Battle"], tag_rank=60, group="action", hashtags=["powersystem"],
      guide="Powers follow clear, distinctive rules that viewers single out for praise."),
    C("animation", ["{n} Best Anime With Amazing Animation", "{n} Anime That Are Pure Eye Candy"],
      research=True, min_score=72, group="craft", media=("anime",), hashtags=["animation", "sakuga"],
      guide="Critics or viewers specifically praise the animation of this show, not only its story."),
    C("dark-story", ["{n} Best Anime With Dark Storylines", "{n} Dark Anime That Don't Hold Back"], question="Which one hit you the hardest?",
      tags=DARK, tag_rank=70, tags_needed=2, min_score=74, group="dark", hashtags=["darkanime"]),
    C("need-to-watch", ["Anime You Can't Miss", "{n} Anime You Need to Watch", "{n} Anime to Watch Before You Die",
                        "{n} Anime Every Fan Should Try Once"], question="How many have you finished?",
      min_score=80, group="all", hashtags=["mustwatchanime"]),
    C("another-season", ["{n} Anime That Deserve Another Season", "{n} Anime That Ended Way Too Soon"],
      no_sequel=True, open_source=True, year_to=-2, min_score=75, group="all", media=("anime",), hashtags=["season2"],
      guide="No new season exists or is announced as of today, and the story had room to go on."),
    C("gets-better", ["{n} Anime That Get Better Every Episode", "{n} Anime You Should Not Drop Early"],
      research=True, min_score=74, group="all",
      guide="Viewers repeatedly say it improves as it goes on, or tell others to push past the start."),
    C("worldbuilding", ["{n} Anime With the Best Worldbuilding", "{n} Anime Worlds That Feel Real"], question="Which world is the most detailed?",
      research=True, min_score=75, group="fantasy", hashtags=["worldbuilding"],
      guide="Its world, history or society is specifically praised as detailed and convincing."),
    C("best-ever", ["{n} Best Anime of All Time", "{n} Anime That Set the Bar"],
      min_score=87, pop_min=40000, group="all", hashtags=["goat"], question="Which one is the best of all time?"),
    C("releasing", ["{n} Best Anime Releasing Right Now", "{n} Ongoing Anime Worth Keeping Up With"],
      status="RELEASING", min_score=75, group="status", hashtags=["ongoing"], question="Which one do you follow every week?"),
    C("completed", ["{n} Completed Anime You Can Binge Now", "{n} Finished Anime With No Waiting"],
      status="FINISHED", min_score=77, group="status", hashtags=["completed", "binge"], question="Which one would you binge first?"),
    C("martial-arts", ["{n} Best Martial Arts Anime", "{n} Martial Arts Anime With Real Skill"],
      tags=["Martial Arts"], tag_rank=80, group="action", hashtags=["martialarts"], question="Who wins in a fair fight?"),
    C("cultivation", ["{n} Anime With Actually Good Cultivation Stories", "{n} Best Cultivation Anime"],
      tags=["Cultivation"], tag_rank=60, min_score=74, media=("manhwa", "manhua"), group="fantasy",
      hashtags=["cultivation", "murim"], question="Which cultivation world would you survive in?"),
    C("regression", ["{n} Best Regression Anime", "{n} Anime Where the MC Gets a Second Chance"],
      genres=["Fantasy"], words=REGRESSION, min_score=73, media=COMICS, group="second-life", hashtags=["regression"],
      question="What would you change with a second chance?"),
    C("reincarnation", ["{n} Best Reincarnation Anime", "{n} Anime About Starting Over in a New Life"],
      tags=["Reincarnation"], tag_rank=80, min_score=73, group="second-life", hashtags=["reincarnation"],
      question="Which new life would you pick?"),
    C("tower", ["{n} Best Tower Climbing Anime", "{n} Anime Where Everyone Climbs the Tower"],
      words=r"\b(tower|towers|floors)\b", tags=["Dungeon", "Super Power", "Survival", "Death Game", "Magic"], tag_rank=60,
      min_score=72, media=("manga", "manhwa", "manhua"), group="system", hashtags=["towerclimbing"],
      question="Which floor would you make it to?"),
    C("dungeon-system", ["{n} Best Dungeon and System Anime", "{n} Anime Where Leveling Up Is Everything"],
      words=r"\b(dungeons?|level(s|ed|ing)?([- ]up)?|status window|the system|quests?|hunters?)\b",
      tags=["Dungeon", "Video Games", "Virtual World"], tag_rank=60, min_score=72, group="system",
      hashtags=["system", "dungeon"], question="Which system would you want?"),
    C("academy", ["{n} Best Academy Anime", "{n} Academy Anime That Do It Right"],
      words=r"\b(academy|academies)\b", tags=["School", "Boarding School", "Magic"], tag_rank=60, min_score=72,
      group="system", hashtags=["academy"], question="Which academy would you join?"),
    C("artwork", ["{n} Anime With Insanely Good Artwork", "{n} Anime Where Every Panel Is Art"],
      research=True, min_score=76, media=COMICS, group="craft", hashtags=["artwork"],
      question="Whose art style is your favourite?", guide="Critics or readers specifically praise the art of this series."),
    C("character-growth", ["{n} Anime With the Best Character Development", "{n} Anime Where the MC Truly Grows"],
      research=True, min_score=76, group="all", hashtags=["characterdevelopment"],
      question="Which character changed the most?", guide="Reviews or readers specifically praise how its characters change."),
    C("needs-anime", ["{n} Anime That Deserve an Anime Adaptation", "{n} Anime That Need an Anime Adaptation Now"],
      no_anime=True, min_score=78, media=COMICS, group="all", hashtags=["animeadaptation"],
      question="Which one needs an anime first?", guide="No anime exists or is announced as of today."),
    C("year", ["{n} Best Anime of {year}", "{n} Anime That Made {year} Special"], question="What was your favourite that year?",
      special="year", min_score=74, group="era"),
    C("similar", ["{n} Anime to Watch If You Liked {seed}", "{n} Anime Like {seed}",
                  "Anime Better Than {seed}?"], question="What should go on this list next?",
      special="similar", min_score=70, group="all", hashtags=["animelike"]),
]

THEMES = [
    C("villain-is-right", ["{n} Anime Where the Villain Is Right", "{n} Anime Villains Who Had a Point"], question="Which villain had the best point?",
      research=True, guide="The main antagonist's goal or argument is widely defended by viewers."),
    C("weakest-to-strongest", ["{n} Anime Where the Weakest Becomes the Strongest",
                               "{n} Anime With Zero to Hero Main Characters"], question="Who had the best glow up?",
      research=True, guide="The lead starts out clearly weak or looked down on and ends up among the strongest."),
    C("smart-mc", ["{n} Anime Where the MC Outsmarts Everyone"],
      research=True, guide="The lead wins mainly by planning and intelligence, not strength."),
    C("plot-twists", ["{n} Anime With Plot Twists You Won't See Coming"],
      research=True, guide="Known for a major twist. Never reveal the twist anywhere in the post."),
    C("mc-becomes-god", ["Anime Where the MC Becomes a God"], research=True, media=("anime",) + COMICS,
      guide="The lead actually reaches godhood or that level of power. Do not spoil how."),
    C("death-game", ["{n} Anime Where One Mistake Gets You Killed"], tags=["Death Game"]),
    C("time-loop", ["{n} Anime Where Time Is the Real Enemy"], tags=["Time Loop", "Time Manipulation"]),
    C("found-family", ["{n} Anime With the Best Found Families"], tags=["Found Family"], tag_rank=80),
    C("cozy", ["{n} Cozy Anime to Watch When You're Stressed"], tags=["Iyashikei"]),
    C("tearjerker", ["{n} Anime That Will Break Your Heart"], tags=["Tragedy"], tag_rank=80, genres=["Drama"]),
    C("anti-hero", ["{n} Anime Where the Hero Isn't a Good Guy"], tags=["Anti-Hero"], tag_rank=80),
    C("post-apocalyptic", ["{n} Anime Set After the World Ended"], tags=["Post-Apocalyptic"], tag_rank=80),
    C("action-heroines", ["{n} Action Anime With Badass Female Leads"], genres=["Action"],
      tags=["Female Protagonist"], tag_rank=80, genre_rank=60),
]
for _t in THEMES:
    _t.kind = "theme"
    _t.group = _t.group or _t.key

ALL = {c.key: c for c in CORE + THEMES}

LABELS = {"overpowered-mc": "Overpowered main characters", "dungeon-system": "Dungeons and systems", "best-ever": "Best of all time",
          "releasing": "Currently releasing", "dark-story": "Dark storylines", "needs-anime": "Deserves an anime",
          "mc-becomes-god": "MC becomes a god", "smart-mc": "Smart main characters", "year": "Best of a year",
          "similar": "Similar to a popular title", "tower": "Tower climbing", "academy": "Academy stories",
          "revenge": "Revenge stories", "need-to-watch": "Must see", "character-growth": "Character development"}


def catalog() -> list[dict]:
    """The regular and themed categories, for the dashboard."""
    return [{"key": c.key, "label": LABELS.get(c.key, c.key.replace("-", " ").capitalize()), "media": list(c.media),
             "mixed": set(c.media) == set(ANY) and not c.special} for c in CORE + THEMES] + formats.catalog()
