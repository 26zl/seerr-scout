"""Turns words such as 'christmas', 'disney', '80s' or 'Tom Hanks' into Seerr filters."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from .ranking import words
from .seerr import Seerr
from .titles import Kind, clean

Field = Literal["genre", "keywords", "studio", "network"]

# TMDB's genre ids. The two media types have different sets, and series have no horror or romance.
GENRES: dict[str, dict[Kind, int]] = {
    "action": {"movie": 28, "tv": 10759},
    "adventure": {"movie": 12, "tv": 10759},
    "animation": {"movie": 16, "tv": 16},
    "comedy": {"movie": 35, "tv": 35},
    "crime": {"movie": 80, "tv": 80},
    "documentary": {"movie": 99, "tv": 99},
    "drama": {"movie": 18, "tv": 18},
    "family": {"movie": 10751, "tv": 10751},
    "fantasy": {"movie": 14, "tv": 10765},
    "history": {"movie": 36},
    "horror": {"movie": 27},
    "kids": {"movie": 10751, "tv": 10762},
    "music": {"movie": 10402},
    "mystery": {"movie": 9648, "tv": 9648},
    "reality": {"tv": 10764},
    "romance": {"movie": 10749},
    "science fiction": {"movie": 878, "tv": 10765},
    "soap": {"tv": 10766},
    "talk": {"tv": 10767},
    "thriller": {"movie": 53},
    "war": {"movie": 10752, "tv": 10768},
    "western": {"movie": 37, "tv": 37},
}
GENRE_NAMES: dict[str, tuple[str, ...]] = {
    "animated": ("animation",),
    "cartoon": ("animation",),
    "children": ("kids",),
    "funny": ("comedy",),
    "historical": ("history",),
    "romantic": ("romance",),
    "romantic comedy": ("romance", "comedy"),
    "romcom": ("romance", "comedy"),
    "rom com": ("romance", "comedy"),
    "scary": ("horror",),
    "sci fi": ("science fiction",),
    "scifi": ("science fiction",),
    "soap opera": ("soap",),
    "talk show": ("talk",),
}

# TMDB's company ids for films and network ids for series. A company search for "disney" lists
# dozens of subsidiaries and not Walt Disney Pictures, so the best-known names are kept here.
STUDIOS: dict[str, dict[Kind, tuple[int, ...]]] = {
    "20th century fox": {"movie": (25, 127928), "tv": (19,)},
    "a24": {"movie": (41077,)},
    "aardman": {"movie": (297,)},
    "abc": {"tv": (2,)},
    "adult swim": {"tv": (80,)},
    "amazon": {"movie": (20580,), "tv": (1024,)},
    "amc": {"tv": (174,)},
    "apple": {"movie": (194232,), "tv": (2552,)},
    "apple tv": {"movie": (194232,), "tv": (2552,)},
    "bbc": {"movie": (288, 3324), "tv": (4, 332, 3)},
    "blumhouse": {"movie": (3172,)},
    "cartoon network": {"tv": (56,)},
    "cbs": {"tv": (16,)},
    "channel 4": {"tv": (26,)},
    "columbia pictures": {"movie": (5,)},
    "comedy central": {"tv": (47,)},
    "dc": {"movie": (429, 9993, 128064, 184898)},
    "disney": {"movie": (2, 3166, 6125), "tv": (2739, 54, 44)},
    "disney channel": {"tv": (54,)},
    "disney plus": {"tv": (2739,)},
    "dreamworks": {"movie": (521, 7)},
    "fox": {"movie": (25, 127928), "tv": (19,)},
    "fx": {"tv": (88,)},
    "ghibli": {"movie": (10342,)},
    "hbo": {"movie": (7429, 3268), "tv": (49, 3186, 8304)},
    "hulu": {"tv": (453,)},
    "illumination": {"movie": (6704,)},
    "lionsgate": {"movie": (1632,)},
    "lucasfilm": {"movie": (1,)},
    "marvel": {"movie": (420, 7505)},
    "marvel studios": {"movie": (420,)},
    "mgm": {"movie": (21,), "tv": (6219,)},
    "miramax": {"movie": (14,)},
    "nbc": {"tv": (6,)},
    "netflix": {"movie": (178464,), "tv": (213,)},
    "new line cinema": {"movie": (12,)},
    "nickelodeon": {"movie": (2348,), "tv": (13,)},
    "nrk": {"tv": (379,)},
    "paramount": {"movie": (4,), "tv": (4330, 2076)},
    "peacock": {"tv": (3353,)},
    "pixar": {"movie": (3,)},
    "prime video": {"movie": (20580,), "tv": (1024,)},
    "showtime": {"tv": (67,)},
    "sony": {"movie": (34, 5)},
    "starz": {"tv": (318,)},
    "studio ghibli": {"movie": (10342,)},
    "syfy": {"tv": (77,)},
    "cw": {"tv": (71,)},
    "the cw": {"tv": (71,)},
    "toei animation": {"movie": (5542,)},
    "universal": {"movie": (33,)},
    "walt disney": {"movie": (2, 3166, 6125), "tv": (2739, 54, 44)},
    "warner": {"movie": (174,)},
    "warner bros": {"movie": (174,)},
}

LANGUAGES: dict[str, str] = {
    "arabic": "ar",
    "cantonese": "cn",
    "chinese": "zh",
    "czech": "cs",
    "danish": "da",
    "dutch": "nl",
    "english": "en",
    "finnish": "fi",
    "french": "fr",
    "german": "de",
    "greek": "el",
    "hebrew": "he",
    "hindi": "hi",
    "hungarian": "hu",
    "icelandic": "is",
    "indonesian": "id",
    "italian": "it",
    "japanese": "ja",
    "korean": "ko",
    "norwegian": "no",
    "persian": "fa",
    "polish": "pl",
    "portuguese": "pt",
    "romanian": "ro",
    "russian": "ru",
    "spanish": "es",
    "swedish": "sv",
    "tamil": "ta",
    "telugu": "te",
    "thai": "th",
    "turkish": "tr",
    "ukrainian": "uk",
}

PREFIXES = ("genre", "theme", "studio", "person", "language")
# A person whose best-known title has this many votes is who a bare name means.
FAMOUS_VOTES = 500
MAX_KEYWORDS = 10

_FILLER = {"best", "top", "great", "good", "movie", "film", "series", "show", "tv", "flick", "picture"}
_DECADE = re.compile(r"(?:the )?['\u2019]?(19|20)?(\d)0['\u2019]?s")
_YEARS = re.compile(r"((?:18|19|20)\d\d)(?:\s*(?:-|\u2013|to)\s*((?:18|19|20)\d\d))?")


@dataclass(frozen=True)
class Filter:
    """One Seerr filter. Every genre in it must match; for the other fields any id will do."""

    field: Field
    ids: tuple[int, ...]

    @property
    def queries(self) -> list[dict[str, str | int]]:
        """The queries that together list every match. Seerr takes one studio or network at a time."""
        if self.field in ("studio", "network"):
            return [{self.field: number} for number in self.ids]
        return [{self.field: ("," if self.field == "genre" else "|").join(map(str, self.ids))}]


@dataclass(frozen=True)
class Person:
    tmdb_id: int
    name: str
    votes: int


@dataclass(frozen=True)
class Term:
    text: str
    meaning: str = ""
    filters: Mapping[Kind, Filter] = field(default_factory=dict)
    person: int | None = None
    years: tuple[int, int] | None = None
    language: str = ""
    # Keywords that only contain the words: "hostage situation" for "hostage".
    near: tuple[int, ...] = ()

    @property
    def known(self) -> bool:
        return bool(self.filters or self.person or self.years or self.language)


def _key(name: str) -> str:
    return " ".join(words(name))


_GENRES = {_key(name): (name,) for name in GENRES} | {_key(name): names for name, names in GENRE_NAMES.items()}
_STUDIOS = {_key(name): ids for name, ids in STUDIOS.items()}
_LANGUAGES = {_key(name): (name, code) for name, code in LANGUAGES.items()}
_FILLER_KEYS = {_key(word) for word in _FILLER}
# Words that only say what kind of list is wanted, as in "popular" or "of all time". In "time loop" they matter.
_EMPTY_KEYS = _FILLER_KEYS | set(
    words("a all current ever famous latest most new newest now of popular recent recommended right the time")
)


def says_nothing(text: str) -> bool:
    """Whether these words only repeat that a list of titles is wanted, as those of a small model often do."""
    return all(word in _EMPTY_KEYS for word in words(text))


class Terms:
    def __init__(self, seerr: Seerr) -> None:
        self._seerr = seerr

    async def resolve(self, text: str, kinds: Sequence[Kind], *, makers: bool = True) -> Term:
        """Find out what a word means for these media types. 'studio:x' and the like force a meaning.

        Without `makers` only the best-known studios count: some company is called almost any word.
        """
        prefix, colon, rest = text.partition(":")
        only = prefix.strip().lower() if colon and prefix.strip().lower() in PREFIXES else ""
        name = clean(rest if only else text, 80)
        parts = words(name)
        key = " ".join(part for part in parts if part not in _FILLER_KEYS) or " ".join(parts)

        if not only and (years := _years(name)):
            return Term(text, f"{years[0]}-{years[1]}" if years[0] != years[1] else str(years[0]), years=years)
        if only in ("", "language") and key in _LANGUAGES:
            language, code = _LANGUAGES[key]
            return Term(text, f"{language} (original language)", language=code)

        filters: dict[Kind, Filter] = {}
        meaning = ""
        if only in ("", "genre") and key in _GENRES:
            names = _GENRES[key]
            meaning = f"{' and '.join(names)} (genre)"
            for kind in kinds:
                if all(kind in GENRES[genre] for genre in names):
                    filters[kind] = Filter("genre", tuple(GENRES[genre][kind] for genre in names))
        elif only in ("", "studio") and key in _STUDIOS:
            meaning = f"{name} (studio or network)"
            for kind in kinds:
                if kind in _STUDIOS[key]:
                    filters[kind] = Filter("studio" if kind == "movie" else "network", _STUDIOS[key][kind])

        missing = [kind for kind in kinds if kind not in filters]
        if not missing or only == "genre":
            return Term(text, meaning, filters)
        if filters or meaning:
            # The name has no genre or studio of its own for this media type; a keyword may cover it.
            keywords, _ = await self._keywords(key, name)
            filters |= {kind: Filter("keywords", keywords) for kind in missing if keywords}
            return Term(text, meaning, filters)
        return await self._look_up(text, name, key, only, missing, makers=makers)

    async def theme(self, word: str, kinds: Sequence[Kind]) -> Term:
        """The keyword that is exactly this word, if there is one."""
        exact, _ = await self._keywords(" ".join(words(word)), clean(word, 80))
        return Term(word, f"{word} (theme)", {kind: Filter("keywords", exact) for kind in kinds} if exact else {})

    async def famous(self, name: str) -> str:
        """The well-known person with this full name, or nothing."""
        key = _key(name)
        people = await self._people(key, clean(name, 80)) if " " in key else ()
        return next((person.name for person in people if person.votes >= FAMOUS_VOTES), "")

    async def _look_up(self, text: str, name: str, key: str, only: str, kinds: Sequence[Kind], *, makers: bool) -> Term:
        (exact, near), companies, people = await asyncio.gather(
            self._keywords(key, name) if only in ("", "theme") else _nothing(),
            self._companies(key, name) if only == "studio" or (makers and not only) else _none(),
            self._people(key, name) if only in ("", "person") else _none(),
        )
        famous = next((person for person in people if person.votes >= FAMOUS_VOTES), None)
        if famous and (only == "person" or not exact or len(key.split()) > 1):
            return Term(text, f"{famous.name} (person)", person=famous.tmdb_id)
        if exact:
            return Term(text, f"{name} (theme)", {kind: Filter("keywords", exact) for kind in kinds}, near=near)
        if companies and "movie" in kinds:
            return Term(text, f"{name} (studio)", {"movie": Filter("studio", companies)})
        if people:
            return Term(text, f"{people[0].name} (person)", person=people[0].tmdb_id)
        if near:
            return Term(text, f"{name} (part of a theme)", {kind: Filter("keywords", near) for kind in kinds})
        return Term(text)

    async def _keywords(self, key: str, name: str) -> tuple[tuple[int, ...], tuple[int, ...]]:
        """TMDB keywords that say exactly this, and keywords that only contain it."""
        exact, near = _sorted_out(key, _results(await self._seerr.get("/search/keyword", query=_query(name), page=1)))
        if not exact and key != name.lower():
            # The search ranks other plurals above the word itself.
            exact, more = _sorted_out(key, _results(await self._seerr.get("/search/keyword", query=key, page=1)))
            near += more
        return exact[:MAX_KEYWORDS], tuple(dict.fromkeys(near))[:MAX_KEYWORDS]

    async def _companies(self, key: str, name: str) -> tuple[int, ...]:
        found = _results(await self._seerr.get("/search/company", query=_query(name), page=1))
        return tuple(int(company["id"]) for company in found if _key(str(company.get("name", ""))) == key)[:5]

    async def _people(self, key: str, name: str) -> tuple[Person, ...]:
        """People with this full name, or with this last name when one word is given."""
        found = _results(await self._seerr.get("/search", query=_query(name), page=1))
        people: list[Person] = []
        for result in found:
            if result.get("mediaType") != "person":
                continue
            person = words(str(result.get("name", "")))
            votes = max((int(title.get("voteCount") or 0) for title in result.get("knownFor") or []), default=0)
            if " ".join(person) == key or (person and person[-1] == key and votes >= FAMOUS_VOTES):
                people.append(Person(int(result["id"]), clean(result.get("name"), 60), votes))
        return tuple(sorted(people, key=lambda person: -person.votes))


def _years(text: str) -> tuple[int, int] | None:
    value = text.strip().lower()
    if match := _DECADE.fullmatch(value):
        century = match[1] or ("19" if int(match[2]) >= 3 else "20")
        first = int(f"{century}{match[2]}0")
        return first, first + 9
    if match := _YEARS.fullmatch(value):
        first, last = int(match[1]), int(match[2] or match[1])
        return min(first, last), max(first, last)
    return None


def _sorted_out(key: str, found: Sequence[Mapping[str, Any]]) -> tuple[tuple[int, ...], tuple[int, ...]]:
    exact: list[int] = []
    near: list[int] = []
    for keyword in found:
        # "viking" also means the keyword "vikings (norsemen)", and "superpower" means "super power".
        label = _key(re.sub(r"\(.*?\)", "", str(keyword.get("name", ""))))
        if label.replace(" ", "") == key.replace(" ", ""):
            exact.append(int(keyword["id"]))
        elif key and set(key.split()) <= set(label.split()):
            near.append(int(keyword["id"]))
    return tuple(exact), tuple(near)


def _query(name: str) -> str:
    # A colon after certain words is an id lookup in Seerr's search.
    return " ".join(name.replace(":", " ").split()) or "-"


def _results(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    results = data.get("results")
    return [result for result in results if isinstance(result, dict)] if isinstance(results, list) else []


async def _nothing() -> tuple[tuple[int, ...], tuple[int, ...]]:
    return (), ()


async def _none() -> tuple[Any, ...]:
    return ()
