"""The recommendation categories: what each one is called, and what an anime
must have on AniList to count as a genuine fit.

kind      core   the regular rotation
          theme  occasional themed posts
          trend  found automatically from what is trending (see autopilot.py)
research  True when the database can't prove the claim ("the villain is right").
          These only run with researched, sourced picks. They are never guessed.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import info as info_mod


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
    guide: str = ""                      # what the researcher must confirm

    def misfit(self, m: dict, researched: bool = False) -> str | None:
        """Why this anime does not belong in the category, or None if it does."""
        for g in self.genres:
            if g not in (m.get("genres") or []):
                return f"not listed as {g}"
            if self.genre_rank and info_mod.genre_rank(g, m.get("tags") or []) < self.genre_rank:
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
        pop = m.get("popularity") or 0
        if pop < self.pop_min:
            return f"popularity {pop} is under {self.pop_min}"
        if self.pop_max and pop > self.pop_max:
            return f"popularity {pop} is over {self.pop_max}, too well known"
        if (m.get("averageScore") or 0) < self.min_score:
            return f"score {m.get('averageScore')} is under {self.min_score}"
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


def release_year(m: dict) -> int | None:
    return m.get("seasonYear") or (m.get("startDate") or {}).get("year")


DARK = ["Tragedy", "Gore", "Torture", "Suicide", "Body Horror", "Cannibalism", "Human Experimentation",
        "Slavery", "Death Game"]
C = Category

CORE = [
    C("new-gen", ["{n} Best New Gen Anime", "{n} New Gen Anime Already Worth the Hype",
                  "{n} Modern Anime You Can't Skip"],
      year_from=2020, min_score=75, group="era", hashtags=["newgenanime"]),
    C("old-gen", ["{n} Best Old Gen Anime", "{n} Old Gen Anime That Still Hit Today",
                  "{n} Classic Anime Worth Going Back For"],
      year_to=2009, min_score=74, group="era", hashtags=["oldgenanime", "classicanime"]),
    C("underrated", ["{n} Underrated Anime", "{n} Underrated Anime You Need to Try",
                     "{n} Anime That Deserve Way More Love"],
      pop_max=70000, min_score=69, group="gems", hashtags=["underratedanime"]),
    C("hidden-gem", ["{n} Hidden Gem Anime", "{n} Hidden Gem Anime You Probably Missed",
                     "{n} Anime Almost Nobody Talks About"],
      pop_max=30000, min_score=70, group="gems", hashtags=["hiddengems"]),
    C("action", ["{n} Best Action Anime", "{n} Action Anime Worth Binging"],
      genres=["Action"], genre_rank=60, min_score=74, group="action", hashtags=["actionanime"]),
    C("romance", ["{n} Best Romance Anime", "{n} Romance Anime Worth Falling For"],
      genres=["Romance"], genre_rank=75, min_score=73, group="romance", hashtags=["romanceanime"]),
    C("isekai", ["{n} Best Isekai Anime", "{n} Isekai Anime Actually Worth Watching"],
      tags=["Isekai"], tag_rank=80, group="fantasy", hashtags=["isekai", "isekaianime"]),
    C("fantasy", ["{n} Best Fantasy Anime", "{n} Fantasy Anime to Get Lost In"],
      genres=["Fantasy"], genre_rank=70, min_score=74, group="fantasy", hashtags=["fantasyanime"]),
    C("psychological", ["{n} Best Psychological Anime", "{n} Anime That Mess With Your Head"],
      genres=["Psychological"], min_score=74, tag_rank=70,
      tags=["Philosophy", "Memory Manipulation", "Dissociative Identities", "Death Game", "Tragedy", "Suicide",
            "Denpa", "Brainwashing", "Time Loop", "Anti-Hero"], group="dark", hashtags=["psychologicalanime"]),
    C("horror", ["{n} Best Horror Anime", "{n} Horror Anime to Watch With the Lights On"],
      genres=["Horror"], min_score=68, group="dark", hashtags=["horroranime"]),
    C("sports", ["{n} Best Sports Anime", "{n} Sports Anime That Get You Hyped"],
      genres=["Sports"], genre_rank=75, min_score=72, group="sports", hashtags=["sportsanime"]),
    C("adventure", ["{n} Best Adventure Anime", "{n} Adventure Anime Worth the Journey"],
      genres=["Adventure"], genre_rank=60, min_score=73, group="fantasy", hashtags=["adventureanime"]),
    C("comedy", ["{n} Best Comedy Anime", "{n} Anime That Will Actually Make You Laugh"],
      genres=["Comedy"], genre_rank=75, min_score=74, group="comedy", hashtags=["comedyanime", "funnyanime"]),
    C("overpowered-mc", ["{n} Best Anime With Overpowered Main Characters",
                         "{n} Anime Where the MC Is Way Too Strong"],
      research=True, genres=["Action"], group="action", hashtags=["opmc", "overpoweredmc"],
      guide="The main character clearly outclasses nearly everyone for most of the show."),
    C("revenge", ["{n} Best Anime With Revenge Stories", "{n} Anime Where Revenge Is Everything"],
      tags=["Revenge"], tag_rank=85, group="dark", hashtags=["revengeanime"]),
    C("power-systems", ["{n} Best Anime With Unique Power Systems", "{n} Anime With Genius Power Systems"],
      research=True, tags=["Super Power", "Magic", "Alchemy", "Cultivation", "Exorcism", "Curses", "Swordplay",
                           "Martial Arts", "Proxy Battle"], tag_rank=60, group="action", hashtags=["powersystem"],
      guide="Powers follow clear, distinctive rules that viewers single out for praise."),
    C("animation", ["{n} Best Anime With Amazing Animation", "{n} Anime That Are Pure Eye Candy"],
      research=True, min_score=72, group="craft", hashtags=["animation", "sakuga"],
      guide="Critics or viewers specifically praise the animation of this show, not only its story."),
    C("dark-story", ["{n} Best Anime With Dark Storylines", "{n} Dark Anime That Don't Hold Back"],
      tags=DARK, tag_rank=70, tags_needed=2, min_score=74, group="dark", hashtags=["darkanime"]),
    C("need-to-watch", ["{n} Anime You Need to Watch", "{n} Anime to Watch Before You Die",
                        "{n} Anime Every Fan Should Try Once"],
      min_score=80, group="all", hashtags=["mustwatchanime"]),
    C("another-season", ["{n} Anime That Deserve Another Season", "{n} Anime That Ended Way Too Soon"],
      no_sequel=True, open_source=True, year_to=-2, min_score=75, group="all", hashtags=["season2"],
      guide="No new season exists or is announced as of today, and the story had room to go on."),
    C("gets-better", ["{n} Anime That Get Better Every Episode", "{n} Anime You Should Not Drop Early"],
      research=True, min_score=74, group="all",
      guide="Viewers repeatedly say it improves as it goes on, or tell others to push past the start."),
    C("worldbuilding", ["{n} Anime With the Best Worldbuilding", "{n} Anime Worlds That Feel Real"],
      research=True, min_score=75, group="fantasy", hashtags=["worldbuilding"],
      guide="Its world, history or society is specifically praised as detailed and convincing."),
    C("year", ["{n} Best Anime of {year}", "{n} Anime That Made {year} Special"],
      special="year", min_score=74, group="era"),
    C("similar", ["{n} Anime to Watch If You Liked {seed}", "{n} Anime Like {seed}"],
      special="similar", min_score=70, group="all", hashtags=["animelike"]),
]

THEMES = [
    C("villain-is-right", ["{n} Anime Where the Villain Is Right", "{n} Anime Villains Who Had a Point"],
      research=True, guide="The main antagonist's goal or argument is widely defended by viewers."),
    C("weakest-to-strongest", ["{n} Anime Where the Weakest Becomes the Strongest",
                               "{n} Anime With Zero to Hero Main Characters"],
      research=True, guide="The lead starts out clearly weak or looked down on and ends up among the strongest."),
    C("smart-mc", ["{n} Anime Where the MC Outsmarts Everyone"],
      research=True, guide="The lead wins mainly by planning and intelligence, not strength."),
    C("plot-twists", ["{n} Anime With Plot Twists You Won't See Coming"],
      research=True, guide="Known for a major twist. Never reveal the twist anywhere in the post."),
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
