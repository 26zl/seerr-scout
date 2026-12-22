"""Looks titles up by name."""

from __future__ import annotations

import math
import re
from collections.abc import Sequence

from .ranking import words
from .seerr import Seerr
from .titles import KINDS, Kind, Title

# How much a name counts against fame, in powers of ten of votes: 'Matrix' means The Matrix, not a
# film nobody has seen that is called just that, but 'Room' does not mean Panic Room.
SAME = 2.0
SAME_BUT_ARTICLE = 1.8
BEGINS_WITH = 0.5
# What each place down Seerr's own list costs. It knows names in other languages, which its answers do not hold.
PLACE = 0.1

_YEAR = re.compile(r"\s*\((\d{4})\)\s*$")
_ARTICLES = frozenset(words("the a an"))


async def by_name(seerr: Seerr, name: str, kinds: Sequence[Kind] = KINDS) -> list[Title]:
    """Titles with this name or one like it, the likeliest first. A year in brackets narrows them."""
    year = _YEAR.search(name)
    bare = _without_year(name)
    if not bare:
        return []
    titles = await _search(seerr, bare, bare, kinds)
    if year:
        near = [title for title in titles if title.year and abs(title.year - int(year[1])) <= 1]
        titles = near or await _search(seerr, f"{bare} year:{year[1]}", bare, kinds) or titles
    return titles


def is_like(name: str, title: Title) -> bool:
    """Whether the title is called this. Seerr also finds names in other languages, and names that only resemble it."""
    return _likeness(_without_year(name), title) > 0


def is_called(name: str, title: Title) -> bool:
    """Whether this is the whole name of the title, not only its beginning."""
    return _likeness(_without_year(name), title) >= SAME_BUT_ARTICLE


async def _search(seerr: Seerr, query: str, name: str, kinds: Sequence[Kind]) -> list[Title]:
    data = await seerr.get("/search", query=query, page=1)
    titles = [Title.parse(row, row["mediaType"]) for row in data.get("results") or [] if row.get("mediaType") in kinds]
    score = {
        title.ref: _likeness(name, title) + math.log10(1 + title.votes) - PLACE * place
        for place, title in enumerate(titles)
    }
    return sorted(titles, key=lambda title: -score[title.ref])


def _likeness(name: str, title: Title) -> float:
    wanted, best = words(name), 0.0
    if not wanted:
        return best
    for found in (words(title.name), words(title.original)):
        if found == wanted:
            return SAME
        if _bare(found) == _bare(wanted):
            best = SAME_BUT_ARTICLE
        elif _bare(found)[: len(_bare(wanted))] == _bare(wanted):
            best = max(best, BEGINS_WITH)
    return best


def _bare(name: tuple[str, ...]) -> tuple[str, ...]:
    return name[1:] if len(name) > 1 and name[0] in _ARTICLES else name


def _without_year(name: str) -> str:
    # A colon after certain words is an id lookup in Seerr's search.
    return " ".join(_YEAR.sub("", name).replace(":", " ").split())
