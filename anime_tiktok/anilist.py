"""AniList GraphQL client (https://anilist.co/graphiql) - primary metadata source."""
from __future__ import annotations

import json

from . import http

API = "https://graphql.anilist.co"

MEDIA_FIELDS = """
  id idMal type siteUrl format status source chapters volumes episodes duration seasonYear season isAdult countryOfOrigin
  title { english romaji native } synonyms
  startDate { year month day } endDate { year month day }
  genres averageScore meanScore popularity favourites
  tags { name rank isMediaSpoiler isGeneralSpoiler category }
  studios(isMain: true) { nodes { name } }
  nextAiringEpisode { episode airingAt }
  streamingEpisodes { title thumbnail url site }
  externalLinks { site url type language }
  coverImage { large extraLarge } bannerImage
  trailer { id site thumbnail }
  description(asHtml: false)
  relations { edges { relationType(version: 2) node { id type format status title { romaji english } } } }
"""


def gql(query: str, variables: dict | None = None, cache: bool = True) -> dict:
    payload = {"query": query, "variables": variables or {}}

    def fetch():
        r = http.request("POST", API, json=payload, headers={"Accept": "application/json"})
        data = r.json()
        if "errors" in data and not data.get("data"):
            raise RuntimeError(f"AniList error: {data['errors']}")
        return data["data"]

    if not cache:
        return fetch()
    return http.cached_json("anilist:" + json.dumps(payload, sort_keys=True), fetch)


def get_media(media_id: int) -> dict:
    q = f"query($id:Int){{ Media(id:$id){{ {MEDIA_FIELDS} }} }}"
    return gql(q, {"id": media_id})["Media"]


def search_title(title: str, kind: str = "ANIME", country: str | None = None) -> dict:
    where = "type:" + kind + (f", countryOfOrigin:\"{country}\"" if country else "")
    q = f"query($s:String){{ Media(search:$s, {where}, sort:SEARCH_MATCH){{ {MEDIA_FIELDS} }} }}"
    return gql(q, {"s": title})["Media"]


def relations_of(ids: list[int]) -> list[dict]:
    q = ("query($i:[Int]){ Page(perPage:50){ media(id_in:$i){ id relations { edges { relationType(version: 2) "
         "node { id type } } } } } }")
    return gql(q, {"i": sorted(ids)})["Page"]["media"]


def reader_progress(media_id: int) -> dict[str, list[int]]:
    """How far the readers who updated a comic most recently have got."""
    q = """query($i:Int){
      reading: Page(perPage:50){ mediaList(mediaId:$i, type:MANGA, status:CURRENT, sort:UPDATED_TIME_DESC){ progress } }
      waiting: Page(perPage:50){ mediaList(mediaId:$i, type:MANGA, status_in:[PAUSED, COMPLETED], sort:UPDATED_TIME_DESC){ progress } }
    }"""
    return {k: [x.get("progress") or 0 for x in v["mediaList"]] for k, v in gql(q, {"i": media_id}).items()}


def genre_collection() -> list[str]:
    return gql("{ GenreCollection }")["GenreCollection"]


def tag_collection() -> list[dict]:
    return gql("{ MediaTagCollection { name category isAdult } }")["MediaTagCollection"]


def discover(page: int = 1, per_page: int = 50, **filters) -> tuple[list[dict], bool]:
    """Page through AniList's catalogue with filters (genre_in, tag_in, sort,
    popularity_lesser, averageScore_greater, seasonYear_greater ...)."""
    args = {
        "type": "ANIME",
        "isAdult": False,
        "format_in": filters.pop("format_in", ["TV", "ONA"]),
        "status_in": filters.pop("status_in", ["FINISHED", "RELEASING"]),
        "countryOfOrigin": filters.pop("countryOfOrigin", "JP"),
        **filters,
    }
    types = {
        "type": "MediaType", "isAdult": "Boolean", "format_in": "[MediaFormat]",
        "status_in": "[MediaStatus]", "countryOfOrigin": "CountryCode", "genre_in": "[String]",
        "tag_in": "[String]", "sort": "[MediaSort]", "popularity_lesser": "Int",
        "popularity_greater": "Int", "averageScore_greater": "Int", "startDate_greater": "FuzzyDateInt",
        "startDate_lesser": "FuzzyDateInt", "id_not_in": "[Int]", "search": "String", "minimumTagRank": "Int",
    }
    args = {k: v for k, v in args.items() if v is not None}
    decl = ", ".join(f"${k}:{types[k]}" for k in args)
    use = ", ".join(f"{k}:${k}" for k in args)
    q = (f"query($page:Int,$perPage:Int,{decl}){{ Page(page:$page, perPage:$perPage){{ "
         f"pageInfo {{ hasNextPage }} media({use}){{ {MEDIA_FIELDS} }} }} }}")
    data = gql(q, {"page": page, "perPage": per_page, **args})["Page"]
    return data["media"], data["pageInfo"]["hasNextPage"]


def recommendations(media_id: int, per_page: int = 25, min_rating: int | None = None) -> list[dict]:
    q = (f"query($id:Int,$n:Int){{ Media(id:$id){{ recommendations(perPage:$n, sort:RATING_DESC){{ "
         f"nodes {{ rating mediaRecommendation {{ {MEDIA_FIELDS} }} }} }} }} }}")
    nodes = gql(q, {"id": media_id, "n": per_page})["Media"]["recommendations"]["nodes"]
    return [n["mediaRecommendation"] for n in nodes if n.get("mediaRecommendation")
            and (min_rating is None or (n.get("rating") or 0) >= min_rating)]
