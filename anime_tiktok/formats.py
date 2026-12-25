"""The post formats beyond recommendations and news.

stance  fact     every slide is backed by sources
        opinion  a take; always labelled "Opinion"
shape   how the slides are laid out (features_build.py)
spoil   the format can't be done without spoilers, so the post must say what it spoils"""
from __future__ import annotations

from dataclasses import dataclass

ANY = ("anime", "manga", "manhwa", "manhua")
# group: (name, slide colour, what to save the post for)
GROUPS = {
    "character": ("Characters", (255, 210, 31), "next rewatch"),
    "details": ("Hidden details", (196, 160, 255), "next rewatch"),
    "adaptation": ("Manga vs anime", (110, 214, 255), "next read"),
    "explained": ("Explained", (126, 231, 150), "next rewatch"),
    "similar": ("Recommended", (255, 210, 31), "list"),
}


@dataclass(frozen=True)
class Format:
    key: str
    label: str
    group: str
    shape: str
    stance: str
    example: str
    guide: str
    media: tuple = ANY
    spoil: bool = False
    question: str = ""

    @property
    def category(self) -> str:
        return f"feature:{self.key}"


F = Format
_LIST = [
    # 1. characters
    F("overlooked", "Overlooked characters", "character", "cast", "opinion", "Side Characters Who Deserve More", "Good characters few people talk about. Prefer low favourites counts. No order, no ranking.", question="Who did I miss?"),
    F("side-characters", "Heroes and side characters", "character", "cast", "opinion", "Side Characters Worth Watching For", "Supporting characters who carry their series. No order, no ranking.", question="Who is your favourite side character?"),
    F("character-facts", "Character facts", "character", "points", "fact", "5 Facts About Levi", "Surprising but sourced facts: names, design, author comments. Not their backstory.", question="Which one surprised you?"),
    # 2. hidden details
    F("easter-eggs", "Easter eggs", "details", "points", "fact", "Easter Eggs You Missed", "Hidden references that are documented.", spoil=True, question="Did you catch them all?"),
    F("foreshadowing", "Foreshadowing", "details", "points", "fact", "It Was Foreshadowed All Along", "Early hint, then what it pointed to.", spoil=True, question="Which one did you notice?"),
    F("overlooked-details", "Overlooked details", "details", "points", "fact", "Details You Probably Missed", "Small things in art, names or background.", spoil=True, question="What else did people miss?"),
    F("mysteries", "Unsolved mysteries", "details", "points", "fact", "Mysteries Still Unsolved", "Questions the story itself has left open. Check they are still open.", spoil=True, question="What is your answer?"),
    F("connections", "Hidden connections", "details", "points", "fact", "How These Characters Are Connected", "Documented links between characters and events.", spoil=True, question="Did you know?"),
    # 3. manga vs anime
    F("panel-vs-scene", "Manga and anime side by side", "adaptation", "versus", "fact", "Manga vs Anime: Same Scene", "How the same moments differ. left = the comic, right = the anime.", spoil=True, question="Which version is better?"),
    F("cut-content", "Cut from the anime", "adaptation", "points", "fact", "What the Anime Left Out", "Chapters, scenes or lines that were removed.", spoil=True, question="Should they have kept it?"),
    F("anime-original", "Anime-original scenes", "adaptation", "points", "fact", "Scenes Only in the Anime", "What the adaptation added.", ("anime",), True, "Better with or without?"),
    F("design-changes", "Design changes", "adaptation", "versus", "fact", "How the Designs Changed", "Looks in the comic against the anime.", question="Which design wins?"),
    F("pacing", "Story and pacing", "adaptation", "versus", "fact", "Why the Manga Feels Different", "Chapters per episode, order of events, tone.", spoil=True, question="Manga or anime first?"),
    F("where-to-read", "Where to start reading", "adaptation", "points", "fact", "Finished the Anime? Start Here", "The chapter that continues each season. Needs two sources that agree on the chapter.", question="Are you reading ahead?"),
    F("faithful", "Is it faithful", "adaptation", "versus", "opinion", "Is the Anime Faithful?", "What it keeps and changes, then a verdict.", spoil=True, question="Faithful enough?"),
    # 4. explained
    F("power-explained", "Power systems explained", "explained", "points", "fact", "Nen Explained in 60 Seconds", "The rules, one per slide, for someone new.", question="Which type would you be?"),
    F("story-explained", "Story explained", "explained", "points", "fact", "The Story, Made Simple", "A confusing plot in order.", spoil=True, question="What still confuses you?"),
    F("world-explained", "Worlds and organizations", "explained", "points", "fact", "The World Government Explained", "Who runs what and how the parts fit together.", spoil=True, question="Which side would you join?"),
    F("timeline", "Timelines", "explained", "points", "fact", "The Full Timeline", "Dated or ordered events only as the source gives them.", spoil=True, question="Which event mattered most?"),
    F("relationships", "Relationships explained", "explained", "points", "fact", "Who Is Related to Who", "Family, teachers, rivals.", spoil=True, question="Which bond is the best?"),
    F("ranks-explained", "Ranks, races and factions", "explained", "points", "fact", "The Ranking System Explained", "Each class or faction and what sets it apart.", question="Which rank would you be?"),
    # 5. similar series
    F("read-next", "If you liked a series", "similar", "picks", "opinion", "If You Loved Solo Leveling, Read These 5", "Match what people love about the seed, not just its genre.", question="What should I add?"),
    F("after-finishing", "What to try after", "similar", "picks", "opinion", "What to Watch After Hunter x Hunter", "For someone who just finished the seed.", question="What did you start next?"),
    F("genius-lead", "Genius main characters", "similar", "picks", "opinion", "Manga With Genius Main Characters", "The lead wins by thinking.", question="Smartest lead ever?"),
    F("villain-lead", "Villain main characters", "similar", "picks", "opinion", "Manhwa Where the Lead Is the Villain", "The lead is a villain, or is reborn as one.", question="Best villain lead?"),
    F("unique-powers", "Unique power systems", "similar", "picks", "opinion", "Series With Unique Power Systems", "Powers with rules you haven't seen elsewhere.", question="Which power would you pick?"),
    F("op-lead", "Overpowered main characters", "similar", "picks", "opinion", "Manhua With Overpowered Leads", "The lead outclasses nearly everyone, and it is fun to read.", question="Most overpowered lead?"),
    F("same-theme", "Same theme or character type", "similar", "picks", "opinion", "If You Like Quiet, Deadly Heroes", "One theme, mood or character type that ties the picks together. Find your own.", question="What fits this list too?"),
]
FORMATS = {f.key: f for f in _LIST}


def catalog() -> list[dict]:
    """Entries for the dashboard's category list."""
    return [{"key": f.category, "label": f"{GROUPS[f.group][0]}: {(f.label[0].lower() + f.label[1:]).removesuffix(' explained')}", "media": list(f.media),
             "mixed": f.media == ANY} for f in _LIST]
