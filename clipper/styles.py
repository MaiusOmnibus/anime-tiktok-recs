"""Caption and motion looks. `choose` picks one from the clip's own signals."""
STYLES = {
    # em = letter size in px; colours are RRGGBB
    "bold": dict(font="Anton", file="Anton-Regular.ttf", em=104, upper=True, words=3, chars=17, outline=7, shadow=3,
                 base="FFFFFF", active="FFE100", keyword="35F06A", punch=1.12, push=0.03, pop=True),
    "clean": dict(font="Montserrat ExtraBold", file="Montserrat-ExtraBold.ttf", em=66, upper=False, words=4, chars=22, outline=5, shadow=2,
                  base="FFFFFF", active="FFD23F", keyword="FFD23F", punch=1.06, push=0.025, pop=False),
    "hype": dict(font="Anton", file="Anton-Regular.ttf", em=122, upper=True, words=2, chars=13, outline=9, shadow=4,
                 base="FFFFFF", active="FF3B5C", keyword="FFE100", punch=1.18, push=0.04, pop=True),
}


def choose(features: dict, reactions: float, words_per_s: float) -> str:
    if reactions >= 2.5 or words_per_s > 3.8:
        return "hype"
    if features.get("emotion", 0) >= 0.45 or reactions > 0.3:
        return "bold"
    return "clean"
