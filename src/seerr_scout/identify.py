"""Finds a title from what someone remembers of it.

Seerr can only search names. TMDB, however, tags titles with keywords ("time loop", "weatherman"),
and Seerr can list the titles that carry one. Each clue becomes such a list, and the names the model
guesses join them. The best are read in full and scored against every clue, so that a wrong guess
sinks and a right one is confirmed.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from itertools import combinations

from .names import by_name
from .ranking import content_words, overlap, rarity, words
from .seerr import Seerr, SeerrError
from .terms import Filter, Term, Terms
from .titles import KINDS, Kind, Title, clean

CATALOGUE: dict[Kind, int] = {"movie": 900_000, "tv": 180_000}
DISCOVER: dict[Kind, str] = {"movie": "/discover/movies", "tv": "/discover/tv"}
PAGES = (1, 2)
# Pairs of clues reach titles too little known to top either list; the rarest clues tell most.
PAIRED_CLUES = 4
READ_IN_FULL = 30
# The right title is among the first eight more often than among the first five; more places find no more of them.
LISTED = 8
# People ask about titles they have seen, so a well-known title wins a close race.
FAME = 3.0
PLAIN_CLUE = 4.0
BROAD_CLUE = 2.0
RAREST = 8.0
RAREST_PART = 6.0
MATCHED = 0.5
# What the words of a clue that is no keyword itself weigh together.
PART_WORDS = 0.5
# A sentence for a clue would otherwise cost a search for every word in it.
PARTS_READ = 4
# What being guessed is worth, best guess first: the model may know the film, but it may also invent one.
GUESSED = (6.0, 4.5, 3.0)
# This many guesses are listed however badly they fit: the model may see in a plot what no score does.
GUESSES_KEPT = 2
AS_ONESELF = frozenset({"self", "himself", "herself"})
# Words that describe any story, so a title that has them is no closer to the right one.
VAGUE = frozenset(
    words(
        """
        across again against always another appear away back based become before begin between boy can cannot
        character child children city country day different does doing early end ending ends every everyone find
        finding finds first friend get gets getting girl go goes going guy instead keep last later life live lives
        living long lot main make makes making man many men mind modern must named never new old only other others
        own people person place play playing plays plot protagonist release same scene set setting small someone
        something star stay story style take takes thing time tries try trying two used using very want wants way
        without woman women work works young
        """
    )
)


@dataclass
class Clue:
    text: str
    term: Term
    weight: float = 1.0
    rarity: dict[Kind, float] = field(default_factory=dict)

    @property
    def words(self) -> frozenset[str]:
        return frozenset(content_words(self.text) or words(self.text))


@dataclass
class Draft:
    title: Title
    carries: set[int] = field(default_factory=set)
    # What the model's own guess adds, 0 when it did not name this title.
    guessed: float = 0.0


@dataclass
class Match:
    title: Title
    score: float
    fits: list[str]
    people: list[str]
    guessed: bool


@dataclass
class Found:
    matches: list[Match]
    clues: list[Clue]


async def identify(
    seerr: Seerr,
    terms: Terms,
    clues: Sequence[str],
    guesses: Sequence[str] = (),
    kinds: Sequence[Kind] = KINDS,
) -> Found:
    read = await _read_clues(terms, clues, kinds)
    guessed, pools = await asyncio.gather(
        _guessed(seerr, guesses, kinds),
        asyncio.gather(*(_candidates(seerr, read, kind) for kind in kinds)),
    )
    drafts = {draft.title.ref: draft for pool in pools for draft in pool}
    for title, worth in guessed:
        draft = drafts.setdefault(title.ref, Draft(title))
        draft.guessed = max(draft.guessed, worth)
    ranked = sorted(drafts.values(), key=lambda draft: (not draft.guessed, -_draft_score(draft, read)))
    matches = await asyncio.gather(*(_full_match(seerr, draft, read) for draft in ranked[:READ_IN_FULL]))
    best = sorted((match for match in matches if match), key=lambda match: -match.score)
    kept = [match for match in best if match.guessed][:GUESSES_KEPT]
    others = [match for match in best if match not in kept][: LISTED - len(kept)]
    return Found(sorted(kept + others, key=lambda match: -match.score), read)


async def _guessed(seerr: Seerr, guesses: Sequence[str], kinds: Sequence[Kind]) -> list[tuple[Title, float]]:
    """The best-known title of each media type with a guessed name, and what the guess is worth."""
    found = await asyncio.gather(*(by_name(seerr, name, kinds) for name in guesses))
    named: list[tuple[Title, float]] = []
    for place, titles in enumerate(found):
        worth = GUESSED[min(place, len(GUESSED) - 1)]
        first = (next((title for title in titles if title.kind == kind), None) for kind in kinds)
        named += [(title, worth) for title in first if title]
    return named


async def _read_clues(terms: Terms, clues: Sequence[str], kinds: Sequence[Kind]) -> list[Clue]:
    found = await asyncio.gather(*(terms.resolve(clue, kinds, makers=False) for clue in clues))
    read = [Clue(clue, term) for clue, term in zip(clues, found, strict=True)]
    # A clue nobody has tagged may still hold a word that is one: "chemistry teacher" has "teacher".
    parts = [(word, clue) for clue in read if not clue.term.known for word in _parts(clue.text)]
    themes = await asyncio.gather(*(terms.theme(word, kinds) for word, _ in parts))
    for (word, clue), term in zip(parts, themes, strict=True):
        if term.known:
            read.append(Clue(word, term, weight=PART_WORDS / len(_parts(clue.text))))
    return read


def _parts(clue: str) -> list[str]:
    kept = [word for word in clue.lower().split() if len(word) > 2 and set(content_words(word)) - VAGUE]
    return list(dict.fromkeys(kept))[:PARTS_READ] if len(clue.split()) > 1 else []


async def _candidates(seerr: Seerr, clues: list[Clue], kind: Kind) -> list[Draft]:
    """Titles that carry at least one clue, from the lists and from the people named."""
    found: dict[int, Draft] = {}

    def add(titles: list[Title], *carried: Clue) -> None:
        for title in titles:
            draft = found.setdefault(title.tmdb_id, Draft(title))
            draft.carries.update(id(clue) for clue in carried)

    lists = [(clue, query, page) for clue in clues for query in _queries(clue, kind) for page in PAGES]
    answers = await asyncio.gather(*(_discover(seerr, kind, query, page) for _, query, page in lists))
    for (clue, _, _), (titles, total) in zip(lists, answers, strict=True):
        clue.rarity[kind] = min(rarity(total, CATALOGUE[kind]), clue.rarity.get(kind, math.inf))
        add(titles, clue)

    tagged = [clue for clue in clues if clue.weight == 1 and _is_tag(clue, kind)]
    telling = sorted(tagged, key=lambda clue: -clue.rarity[kind])[:PAIRED_CLUES]
    pairs = list(combinations(telling, 2))
    pairs += [(clue, spoken) for clue in telling for spoken in clues if spoken.term.language]
    both = await asyncio.gather(*(_discover(seerr, kind, _both(*pair, kind), 1) for pair in pairs))
    for pair, (titles, _) in zip(pairs, both, strict=True):
        add(titles, *pair)

    people = [clue for clue in clues if clue.term.person]
    credited = await asyncio.gather(*(person_titles(seerr, clue.term.person or 0, kind) for clue in people))
    for clue, titles in zip(people, credited, strict=True):
        add(titles, clue)
    return list(found.values())


def _is_tag(clue: Clue, kind: Kind) -> bool:
    return kind in clue.term.filters and clue.term.filters[kind].field == "keywords"


def _queries(clue: Clue, kind: Kind) -> list[dict[str, str | int]]:
    """The lists a clue leads to. A genre or a decade fits too many titles to lead anywhere."""
    if clue.term.language:
        return [{"language": clue.term.language}]
    chosen = clue.term.filters.get(kind)
    if chosen is None or chosen.field == "genre":
        return []
    if chosen.field == "keywords":
        return Filter("keywords", chosen.ids + clue.term.near).queries
    return chosen.queries[:3]


def _both(one: Clue, other: Clue, kind: Kind) -> dict[str, str | int]:
    first = one.term.filters[kind].ids[0]
    if other.term.language:
        return {"keywords": first, "language": other.term.language}
    return {"keywords": f"{first},{other.term.filters[kind].ids[0]}"}


async def _discover(seerr: Seerr, kind: Kind, filters: dict[str, str | int], page: int) -> tuple[list[Title], int]:
    # What someone remembers may be in any language, whatever is chosen in Seerr.
    query: dict[str, str | int] = {"language": "all", "sortBy": "vote_count.desc", "page": page}
    data = await seerr.get(DISCOVER[kind], **(query | filters))
    return [Title.parse(raw, kind) for raw in data.get("results") or []], int(data.get("totalResults") or 0)


async def person_titles(seerr: Seerr, person: int, kind: Kind) -> list[Title]:
    """What someone acted in as somebody else, directed or created."""
    data = await seerr.get(f"/person/{person}/combined_credits")
    roles = [
        raw
        for raw in data.get("cast") or []
        if raw.get("mediaType") == kind and AS_ONESELF.isdisjoint(words(str(raw.get("character") or "")))
    ]
    roles += [
        raw
        for raw in data.get("crew") or []
        if raw.get("mediaType") == kind and raw.get("job") in ("Director", "Creator", "Screenplay", "Writer")
    ]
    return list({title.tmdb_id: title for title in (Title.parse(raw, kind) for raw in roles)}.values())


def _draft_score(draft: Draft, clues: list[Clue]) -> float:
    title = draft.title
    text = frozenset(words(f"{title.name} {title.overview}"))
    score = FAME * math.log10(1 + title.votes) + draft.guessed
    for clue in clues:
        fit = 1.0 if id(clue) in draft.carries else 0.7 * overlap(clue.words, text)
        score += clue.weight * fit * _importance(clue, title.kind)
    return score


async def _full_match(seerr: Seerr, draft: Draft, clues: list[Clue]) -> Match | None:
    title = draft.title
    try:
        page = await seerr.get(f"/{title.kind}/{title.tmdb_id}")
    except SeerrError:
        return None
    full = Title.parse(page, title.kind)
    tags = {int(tag["id"]): frozenset(words(str(tag.get("name", "")))) for tag in page.get("keywords") or []}
    text = frozenset(words(f"{full.name} {page.get('tagline') or ''} {full.overview}"))
    credited = page.get("credits") or {}
    actors = credited.get("cast") or []
    # The crew of a series does not hold its creators.
    behind = [*(credited.get("crew") or []), *(page.get("createdBy") or [])]
    people = {int(person["id"]) for person in [*actors, *behind]}
    makers = {
        int(maker["id"]) for maker in page.get("productionCompanies" if title.kind == "movie" else "networks") or []
    }

    score, fits = FAME * math.log10(1 + full.votes) + draft.guessed, []
    for clue in clues:
        evidence = _evidence(clue, full, tags, text, people, makers)
        score += clue.weight * evidence * _importance(clue, title.kind)
        if evidence >= MATCHED and clue.weight == 1:
            fits.append(clue.text)
    cast = [clean(person.get("name"), 40) for person in actors[:3]]
    return Match(full, score, fits, cast, guessed=draft.guessed > 0)


def _importance(clue: Clue, kind: Kind) -> float:
    broad = (
        clue.term.years
        or (kind in clue.term.filters and clue.term.filters[kind].field == "genre")
        or clue.words <= VAGUE
    )
    if broad:
        return BROAD_CLUE
    # A word taken out of a longer clue is a rare keyword more often than it is a rare thing.
    return min(clue.rarity.get(kind, PLAIN_CLUE), RAREST if clue.weight == 1 else RAREST_PART)


def _evidence(
    clue: Clue,
    title: Title,
    tags: dict[int, frozenset[str]],
    text: frozenset[str],
    people: set[int],
    makers: set[int],
) -> float:
    """How well one clue fits a title, from 0 to 1."""
    term = clue.term
    if term.person:
        return float(term.person in people)
    if term.language:
        return float(term.language == title.language)
    chosen = term.filters.get(title.kind)
    if chosen and chosen.field == "genre":
        return float(set(chosen.ids) <= title.genres)
    if chosen and chosen.field in ("studio", "network"):
        return float(not makers.isdisjoint(chosen.ids))
    if term.years and title.year and term.years[0] <= title.year <= term.years[1]:
        return 1.0
    if chosen and not tags.keys().isdisjoint(chosen.ids):
        return 1.0
    tagged = max((overlap(clue.words, tag) for tag in tags.values()), default=0.0)
    return max(0.8 * tagged, 0.7 * overlap(clue.words, text))
