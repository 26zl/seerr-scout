"""What the tools do. Every method returns the text the model reads, short enough for a small one."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from itertools import product
from typing import Any, Literal

from .config import Config
from .identify import DISCOVER, identify, person_titles
from .names import by_name, is_called, is_like
from .ranking import MENTION_BONUS, overlap, typical_votes, weighted_rating, words
from .seerr import LostError, RefusedError, Seerr, SeerrError
from .terms import Filter, Term, Terms, says_nothing
from .titles import (
    AVAILABLE,
    BLOCKLISTED,
    KINDS,
    PARTIAL,
    PENDING,
    PROCESSING,
    Kind,
    Scores,
    Title,
    clean,
    parse_reference,
)

log = logging.getLogger(__name__)

Order = Literal["best", "popular", "newest"]

NAMESAKES_SHOWN = 5
REQUESTS_SHOWN = 15
FEW_TITLES = 5
# Below this a rating says little, and a newly announced title has none.
FEW_VOTES = 10
MAX_QUERIES = 8
CREDITS_READ = 25

# Where Seerr asks IMDb and Rotten Tomatoes. An answer does not wait longer than this for them.
SCORES: dict[Kind, str] = {"movie": "/movie/{}/ratingscombined", "tv": "/tv/{}/ratings"}
SCORES_SECONDS = 4

NOUN: dict[Kind, str] = {"movie": "films", "tv": "series"}
REQUEST_STATE = {1: "waiting for approval", 3: "declined", 4: "failed", 5: "in the library"}
SEASON_TAKEN = {PENDING, PROCESSING, PARTIAL, AVAILABLE}
LIMIT_REACHED = "this server's limit is reached"
NOT_TRIED = "not tried, because Seerr stopped answering"

_SEASONS = re.compile(r"(\d{1,3})(?:-(\d{1,3}))?")


class InputError(Exception):
    """The caller can fix this; the text says how."""


@dataclass
class Plan:
    """What will be requested for one title. Once that is tried, one of `filed`, `unsure` and `refused` tells how."""

    title: Title
    seasons: tuple[int, ...] = ()
    skip: str = ""
    filed: str = ""
    unsure: str = ""
    refused: str = ""

    @property
    def cost(self) -> int:
        return 0 if self.skip else max(1, len(self.seasons))

    @property
    def label(self) -> str:
        if not self.seasons:
            return self.title.label
        return f"{self.title.label}, season{'s' if len(self.seasons) > 1 else ''} {_ranges(self.seasons)}"

    @property
    def outcome(self) -> str:
        season = f"season {_ranges(self.seasons)} " if self.seasons else ""
        if self.filed:
            return f"{season}requested now ({self.filed})"
        if self.unsure:
            return f"{season}perhaps requested: {self.unsure}"
        return self.skip or f"{season}not requested: {self.refused}"

    @property
    def short_of_quota(self) -> bool:
        return "quota" in self.refused.lower()

    @property
    def body(self) -> dict[str, Any]:
        body: dict[str, Any] = {"mediaType": self.title.kind, "mediaId": self.title.tmdb_id}
        return body | {"seasons": list(self.seasons)} if self.seasons else body


class Scout:
    def __init__(self, seerr: Seerr, config: Config) -> None:
        self._seerr = seerr
        self._config = config
        self._terms = Terms(seerr)
        self._requesting = asyncio.Lock()

    async def search(self, names: Sequence[str], kind: Kind | None = None) -> str:
        found = await asyncio.gather(*(by_name(self._seerr, name, [kind] if kind else KINDS) for name in names))
        if len(names) == 1:
            return await self._namesakes(names[0], found[0][:NAMESAKES_SHOWN])
        lines, sure = [], []
        rows = iter(await self._lines([titles[0] for titles in found if titles]))
        for name, titles in zip(names, found, strict=True):
            if not titles:
                lines.append(f"not found: {clean(name, 80)}")
            elif is_like(name, titles[0]):
                lines.append(next(rows))
                sure.append(titles[0])
            else:
                lines.append(f"{next(rows)} | another name than {clean(name, 80)}, so check that it is right")
        if not all(found):
            lines.append("For a title the person described without naming it, use identify_title.")
        return "\n".join([*lines, *self._next_step(sure)])

    async def _namesakes(self, name: str, titles: Sequence[Title]) -> str:
        """The titles found for one name. The first is what was asked for, unless the name is a person's."""
        rows = await self._lines(titles)
        lines = [f"{row} | {clean(title.overview, 110)}" for row, title in zip(rows, titles, strict=True)]
        star = "" if any(is_called(name, title) for title in titles) else await self._terms.famous(name)
        if star:
            also = "also " if titles else ""
            lines.append(f"{star} is {also}a person: for titles with them, call top_titles with about ['{star}'].")
            titles = [title for title in titles[:1] if is_like(name, title)]
        elif not titles:
            return f"Nothing is called '{clean(name, 80)}'. If the name is uncertain, use identify_title."
        return "\n".join([*lines, *self._next_step(titles[:1])])

    async def top(self, about: Sequence[str], kind: Kind, order: Order, limit: int) -> str:
        heading, shown, _ = await self._ranked(about, kind, order, limit)
        return await self._list(heading, shown, limit)

    async def request_top(self, about: Sequence[str], kind: Kind, order: Order, limit: int) -> str:
        """Request what is missing from such a list, best first, as far as the limits go. Of a series, its start.

        A list without a theme, or with a word nobody knows, may not be what the person meant, and is only shown.
        """
        heading, shown, understood = await self._ranked(about, kind, order, limit)
        if not understood:
            return await self._list(heading, shown, limit)
        async with self._requesting:
            plans, left = await self._plans([(title.kind, title.tmdb_id) for title in shown], "first")
            todo = [plan for plan in plans if not plan.skip]
            room = min(self._config.max_per_call, left)
            for plan in todo[room:]:
                plan.refused = LIMIT_REACHED
            await self._file(todo[:room])
        outcomes = {plan.title.ref: plan.outcome for plan in plans}
        lines = [heading, *await self._lines([plan.title for plan in plans], outcomes)]
        filed = [plan for plan in plans if plan.filed]
        count = f"{len(filed)} title{'s' if len(filed) > 1 else ''}" if filed else "nothing"
        # Said once more: a small model otherwise tells the person that the titles were requested before.
        lines.append(f"Requested just now: {count}.")
        if any(plan.unsure for plan in plans):
            lines.append("One more may have been requested; look in Seerr.")
        if any(plan.seasons for plan in filed):
            lines.append("Of each series only the first season. For more, call request_titles.")
        return "\n".join(lines) + await self._quota_left(plans)

    async def _list(self, heading: str, shown: Sequence[Title], limit: int) -> str:
        lines = [heading, *await self._lines(shown)]
        if len(shown) < min(limit, FEW_TITLES):
            lines.append("That is all there is. Another English word, or a broader one, may list more.")
        return "\n".join([*lines, *self._next_step(shown)])

    async def _ranked(
        self, about: Sequence[str], kind: Kind, order: Order, limit: int
    ) -> tuple[str, list[Title], bool]:
        """A heading that tells how the words were understood, the titles in order, and whether every word was."""
        terms = await asyncio.gather(*(self._terms.resolve(text, [kind]) for text in about if not says_nothing(text)))
        used = [term for term in terms if kind in term.filters or term.person or term.years or term.language]
        unknown = [clean(term.text, 40) for term in terms if term not in used]
        if unknown and not used:
            raise InputError(
                f"Not known as a genre, theme, studio, person, decade or language for {NOUN[kind]}: "
                f"{', '.join(unknown)}. Try another English word, or a broader one."
            )
        titles = await self._listed(used, kind, order)
        shown = [title for title in titles if title.state != BLOCKLISTED][:limit]
        heading = f"{ {'best': 'Best', 'popular': 'Most popular', 'newest': 'Newest'}[order] } {NOUN[kind]}"
        if used:
            heading += f" for {' + '.join(term.meaning for term in used)}"
        if unknown:
            heading += f" (ignored, not known: {', '.join(unknown)})"
        if order == "best":
            # The other scores stand beside it, and a model otherwise says that they decided.
            heading += ", by TMDB rating and votes"
        if not shown:
            raise InputError(f"{heading}: none found. Try fewer or broader words.")
        return f"{heading}:", shown, bool(used) and not unknown

    async def identify(self, clues: Sequence[str], guesses: Sequence[str] = (), kind: Kind | None = None) -> str:
        kinds = [kind] if kind else KINDS
        found = await identify(self._seerr, self._terms, clues, guesses, kinds)
        if not found.matches:
            return "No title fits. Ask for something else about it: a place, a job, an object, an actor or a decade."
        lines = ["Closest titles, best guess first:"]
        for match in found.matches:
            fits = ", ".join(clean(fit, 40) for fit in match.fits) or "the plot only"
            lines.append(f"{_line(match.title)} | fits: {fits}")
            lines.append(f"  {', '.join(match.people)}. {clean(match.title.overview, 160)}")
        lines.append("If none of them is right, ask the person for one more detail and try again.")
        return "\n".join([*lines, *self._next_step(match.title for match in found.matches[:1])])

    async def similar(self, reference: str) -> str:
        kind, number = _reference(reference)
        data = await self._seerr.get(f"/{kind}/{number}/recommendations", page=1)
        titles = [Title.parse(raw, kind) for raw in data.get("results") or []]
        known = [title for title in titles if title.votes >= FEW_VOTES and title.state != BLOCKLISTED][:10]
        if not known:
            return "No suggestions."
        return "\n".join(["People who liked it also liked:", *await self._lines(known), *self._next_step(known)])

    async def details(self, reference: str) -> str:
        kind, number = _reference(reference)
        page = await self._page(kind, number)
        title = Title.parse(page, kind)
        credited = page.get("credits") or {}
        cast = [clean(person.get("name"), 40) for person in (credited.get("cast") or [])[:5]]
        if kind == "movie":
            makers = [person for person in credited.get("crew") or [] if person.get("job") == "Director"]
            size = f"{page['runtime']} min" if page.get("runtime") else ""
        else:
            makers = page.get("createdBy") or []
            size = _season_summary(page)
        genres = ", ".join(clean(genre.get("name"), 30) for genre in page.get("genres") or [])
        scores = (await self._scores([title])).get(title.ref, Scores())
        both = scores.critics and scores.audience
        lines = [
            _line(title, scores=scores),
            f"Rotten Tomatoes: {scores.critics}% of the critics, {scores.audience}% of the audience" if both else "",
            " | ".join(part for part in (genres, size) if part),
            f"By {', '.join(clean(maker.get('name'), 40) for maker in makers[:2])}" if makers else "",
            f"With {', '.join(cast)}" if cast else "",
            clean(title.overview, 500),
        ]
        return "\n".join(line for line in lines if line)

    async def request(self, references: Sequence[str], seasons: str = "all") -> str:
        """Request titles, skipping what is there already. Nothing is filed if the call breaks a limit."""
        wanted = list(dict.fromkeys(_reference(reference) for reference in references))
        async with self._requesting:
            plans, left = await self._plans(wanted, seasons)
            self._check_limits(plans, left)
            skipped = [f"{plan.label}: {plan.skip}" for plan in plans if plan.skip]
            todo = [plan for plan in plans if not plan.skip]
            if self._config.requests == "dry-run":
                would = "; ".join(plan.label for plan in todo) or "nothing"
                return _report([("Dry run, nothing was requested. It would request", [would]), ("Skipped", skipped)])
            await self._file(todo)
        lines = [
            ("Requested", [f"{plan.label} ({plan.filed})" for plan in todo if plan.filed]),
            ("Perhaps requested", [f"{plan.label}: {plan.unsure}" for plan in todo if plan.unsure]),
            ("Skipped", skipped),
            ("Not requested", [f"{plan.label}: {plan.refused}" for plan in todo if plan.refused]),
        ]
        return _report(lines) + await self._quota_left(todo)

    async def requests(self) -> str:
        rows = await self._latest(REQUESTS_SHOWN)
        if not rows:
            return "Nothing has been requested yet."
        lines = await asyncio.gather(*(self._request_line(row) for row in rows))
        return "\n".join(["Latest requests, newest first:", *lines])

    async def _latest(self, most: int) -> list[dict[str, Any]]:
        """The latest requests of the user this server acts as, newest first."""
        data = await self._seerr.get("/request", take=most, sort="added", requestedBy=self._seerr.user_id, filter="all")
        return data.get("results") or []

    async def _lines(self, titles: Sequence[Title], outcomes: Mapping[str, str] | None = None) -> list[str]:
        """One line for each, with the other scores there are, and with what became of it if that is given."""
        scores = await self._scores(titles)
        return [_line(title, (outcomes or {}).get(title.ref, ""), scores.get(title.ref)) for title in titles]

    async def _scores(self, titles: Sequence[Title]) -> dict[str, Scores]:
        """By title, for those that have any. Seerr asks other sites for them, so nothing may depend on them."""
        found: dict[str, Scores] = {}

        async def read(title: Title) -> None:
            with suppress(SeerrError):
                raw = await self._seerr.get(SCORES[title.kind].format(title.tmdb_id))
                found[title.ref] = Scores.parse(raw, title.kind)

        with suppress(TimeoutError):
            async with asyncio.timeout(SCORES_SECONDS):
                await asyncio.gather(*map(read, titles))
        return found

    def _next_step(self, titles: Iterable[Title]) -> list[str]:
        """Say plainly what is missing. Small models otherwise claim that a list is in the library, or requested."""
        missing = ", ".join(title.ref for title in titles if title.missing)
        if not missing:
            return []
        off = self._config.requests == "off"
        step = "" if off else f" If the person asks for them, call request_titles with {missing}."
        return [f"Nothing has been requested yet.{step}"]

    async def _listed(self, terms: Sequence[Term], kind: Kind, order: Order) -> list[Title]:
        people = [term.person for term in terms if term.person]
        titles = await (
            self._from_credits(people, terms, kind, order) if people else self._discover(terms, kind, order)
        )
        if order != "best":
            return _in_order(titles, order)
        typical = typical_votes(title.votes for title in titles)
        themes = [frozenset(words(term.text)) for term in terms if _is_theme(term, kind)]

        def score(title: Title) -> float:
            text = frozenset(words(f"{title.name} {title.overview}"))
            mentioned = any(overlap(theme, text) == 1 for theme in themes)
            return weighted_rating(title.rating + (MENTION_BONUS if mentioned else 0), title.votes, typical)

        return sorted(titles, key=lambda title: -score(title))

    async def _discover(
        self, terms: Sequence[Term], kind: Kind, order: Order, *, any_language: bool = False
    ) -> list[Title]:
        after, before = (
            ("primaryReleaseDateGte", "primaryReleaseDateLte")
            if kind == "movie"
            else (
                "firstAirDateGte",
                "firstAirDateLte",
            )
        )
        common: dict[str, str | int] = {}
        for term in terms:
            if term.language:
                common["language"] = term.language
            if term.years:
                common |= {after: f"{term.years[0]}-01-01", before: f"{term.years[1]}-12-31"}
        chosen = [term.filters[kind] for term in terms if kind in term.filters]
        # Without a language Seerr keeps to those chosen in its settings, for the user or else for the server.
        if "language" not in common and (any_language or await self._leads_elsewhere(chosen, kind)):
            common["language"] = "all"
        genres = [str(number) for part in chosen if part.field == "genre" for number in part.ids]
        if genres:
            common["genre"] = ",".join(genres)
        makers = [query for part in chosen if part.field in ("studio", "network") for query in part.queries]
        themes = [part for part in chosen if part.field == "keywords"]
        tagged: list[dict[str, str | int]] = [{}]
        if len(themes) == 1:
            tagged = themes[0].queries
        elif themes:
            # One query joins ids by "and" or by "or", not both, so each combination is its own query.
            tagged = [{"keywords": ",".join(map(str, ids))} for ids in product(*(part.ids[:2] for part in themes))]
        queries = [common | maker | tag for maker in makers or [{}] for tag in tagged][:MAX_QUERIES]

        if order == "popular":
            sorts: list[dict[str, str | int]] = [{"sortBy": "popularity.desc", "page": page} for page in (1, 2)]
        elif order == "newest":
            newest = "primary_release_date.desc" if kind == "movie" else "first_air_date.desc"
            sorts = [{"sortBy": newest, "voteCountGte": FEW_VOTES, "page": 1}]
            common_before = str(common.get(before, "9999"))
            queries = [query | {before: min(common_before, date.today().isoformat())} for query in queries]
        else:
            sorts = [{"sortBy": "vote_count.desc", "page": page} for page in (1, 2, 3)]
            sorts += [{"sortBy": "vote_average.desc", "voteCountGte": 300, "page": 1}]
        pages = await asyncio.gather(
            *(self._seerr.get(DISCOVER[kind], **query, **sort) for query in queries for sort in sorts)
        )
        found = [Title.parse(raw, kind) for page in pages for raw in page.get("results") or []]
        return list({title.tmdb_id: title for title in found}.values())

    async def _leads_elsewhere(self, filters: Iterable[Filter], kind: Kind) -> bool:
        """Whether a theme or studio is best known for titles in other languages than those chosen in Seerr.

        Someone who chose English and asks for anime would otherwise be told that there is none.
        """

        async def best_known(named: Filter, **language: str) -> set[int]:
            pages = await asyncio.gather(
                *(
                    self._seerr.get(DISCOVER[kind], **query, **language, sortBy="vote_count.desc", page=1)
                    for query in named.queries
                )
            )
            return {int(raw["id"]) for page in pages for raw in page.get("results") or []}

        for named in filters:
            if named.field != "genre":
                every, kept = await asyncio.gather(best_known(named, language="all"), best_known(named))
                if 2 * len(every & kept) < len(every):
                    return True
        return False

    async def _from_credits(
        self, people: Sequence[int], terms: Sequence[Term], kind: Kind, order: Order
    ) -> list[Title]:
        """Titles every one of these people made. Seerr cannot filter a list by person."""
        credited = await asyncio.gather(*(person_titles(self._seerr, person, kind) for person in people))
        shared = set.intersection(*({title.tmdb_id for title in titles} for titles in credited))
        titles = [title for title in credited[0] if title.tmdb_id in shared]
        for term in terms:
            chosen = term.filters.get(kind)
            if term.years:
                first, last = term.years
                titles = [title for title in titles if title.year and first <= title.year <= last]
            elif term.language:
                titles = [title for title in titles if title.language == term.language]
            elif chosen and chosen.field == "genre":
                titles = [title for title in titles if set(chosen.ids) <= title.genres]
            elif chosen:
                carriers = await self._discover([term], kind, "best", any_language=True)
                titles = [title for title in titles if title.tmdb_id in {other.tmdb_id for other in carriers}]
        pages = await asyncio.gather(
            *(self._page(kind, title.tmdb_id) for title in _in_order(titles, order)[:CREDITS_READ])
        )
        # Credits carry no library status; the details pages do.
        return [Title.parse(page, kind) for page in pages]

    async def _page(self, kind: Kind, number: int) -> dict[str, Any]:
        try:
            return await self._seerr.get(f"/{kind}/{number}")
        except SeerrError as error:
            raise SeerrError(f"Could not read {kind}:{number}; is the id right? {error}") from None

    async def _plans(self, wanted: Iterable[tuple[Kind, int]], seasons: str) -> tuple[list[Plan], int]:
        """What to request of each title, and how many films and seasons are left for these 24 hours."""
        try:
            plans = await asyncio.gather(*(self._plan(kind, number, seasons) for kind, number in wanted))
            return plans, await self._left_today()
        except (InputError, SeerrError) as error:
            raise type(error)(f"Nothing was requested. {error}") from None

    async def _plan(self, kind: Kind, number: int, seasons: str) -> Plan:
        page = await self._page(kind, number)
        title = Title.parse(page, kind)
        if title.state == BLOCKLISTED:
            return Plan(title, skip="blocklisted in Seerr")
        if kind == "movie":
            taken = title.state in SEASON_TAKEN
            return Plan(title, skip=title.state_text if taken else "")
        if not _numbered(page):
            return Plan(title, skip="no seasons to request yet")
        chosen = _chosen_seasons(seasons, title, page)
        missing = tuple(season for season in chosen if season not in _taken_seasons(page))
        return Plan(title, missing, skip="" if missing else "already in the library or requested")

    def _check_limits(self, plans: Iterable[Plan], left: int) -> None:
        cost, most = sum(plan.cost for plan in plans), self._config.max_per_call
        if cost > most:
            parts = ", ".join(f"{plan.title.label}: {plan.cost} seasons" for plan in plans if plan.cost > 1)
            raise InputError(
                f"Nothing was requested. That is {cost} films and seasons, and one call may request {most}"
                f"{f' ({parts})' if parts else ''}. Ask the person what to start with."
            )
        if cost > left:
            raise InputError(
                f"Nothing was requested. That is {cost} films and seasons; this server allows "
                f"{self._config.max_per_day} in 24 hours, and has {left} left."
            )

    async def _left_today(self) -> int:
        """Counted from Seerr's own list, so that a restart or a second copy of this server does not begin again."""
        since = datetime.now(UTC) - timedelta(days=1)
        rows = await self._latest(self._config.max_per_day)
        recent = [row for row in rows if (_moment(row.get("createdAt")) or since) >= since]
        return max(0, self._config.max_per_day - sum(max(1, len(row.get("seasons") or [])) for row in recent))

    async def _file(self, plans: Iterable[Plan]) -> None:
        """Send the requests one at a time, and note on each plan how it went.

        The first follows the count. Before each of the others the count is read again, because another copy of this
        server may be requesting as the same user.
        """
        full: set[Kind] = set()
        lost = False
        for sent, plan in enumerate(plans):
            if lost or plan.title.kind in full:
                plan.refused = NOT_TRIED if lost else "the quota is used up"
                continue
            if sent:
                try:
                    room = plan.cost <= await self._left_today()
                except SeerrError:
                    plan.refused, lost = NOT_TRIED, True
                    continue
                if not room:
                    plan.refused = LIMIT_REACHED
                    continue
            try:
                answer = await self._seerr.create_request(plan.body)
            except LostError as error:
                plan.unsure, lost = str(error), True
            except RefusedError as error:
                plan.refused = clean(error, 120).rstrip(".")
                # A quota with no room for five seasons may have room for one.
                if plan.short_of_quota and plan.cost == 1:
                    full.add(plan.title.kind)
            except SeerrError as error:
                plan.refused = str(error)
            else:
                self._note(plan, answer)

    def _note(self, plan: Plan, answer: dict[str, Any] | None) -> None:
        if answer is None:
            plan.refused = "nothing left to request"
            return
        approved = answer.get("status") == 2
        plan.filed = "approved" if approved else "waiting for approval"
        log.info(
            "requested %s seasons=%s as user %s: request %s, %s",
            plan.title.ref,
            _ranges(plan.seasons) or "-",
            self._seerr.user_id,
            answer.get("id"),
            "approved" if approved else "pending",
        )

    async def _quota_left(self, plans: Iterable[Plan]) -> str:
        if not any(plan.filed or plan.short_of_quota for plan in plans):
            return ""
        try:
            quota = await self._seerr.get(f"/user/{self._seerr.user_id}/quota")
        except SeerrError:
            return ""
        parts = [
            f"{kind.get('remaining', 0)} of {kind['limit']} {noun}"
            for kind, noun in ((quota.get("movie") or {}, "films"), (quota.get("tv") or {}, "seasons"))
            if kind.get("limit")
        ]
        return f"\nQuota left: {' and '.join(parts)}." if parts else ""

    async def _request_line(self, row: dict[str, Any]) -> str:
        media = row.get("media") or {}
        kind: Kind = "movie" if row.get("type") == "movie" else "tv"
        number = int(media.get("tmdbId") or 0)
        try:
            label = Title.parse(await self._page(kind, number), kind).label
        except SeerrError:
            label = "Unknown title"
        seasons = tuple(sorted(int(season["seasonNumber"]) for season in row.get("seasons") or []))
        state = REQUEST_STATE.get(int(row.get("status") or 0)) or _progress(media)
        if row.get("status") == 5 and media.get("status") not in (PARTIAL, AVAILABLE):
            state = "removed from the library"
        parts = [f"{kind}:{number}", label, f"season {_ranges(seasons)}" if seasons else "", state]
        return " | ".join(part for part in parts if part) + f" | {_day(row.get('createdAt'))}"


def _in_order(titles: Iterable[Title], order: Order) -> list[Title]:
    """The newest that are out, the most popular, or else those with the most votes."""
    if order == "newest":
        today = date.today().isoformat()
        out = [title for title in titles if title.votes >= FEW_VOTES and "" < title.date <= today]
        return sorted(out, key=lambda title: title.date, reverse=True)
    return sorted(titles, key=lambda title: -(title.popularity if order == "popular" else title.votes))


def _line(title: Title, outcome: str = "", scores: Scores | None = None) -> str:
    parts = (f"TMDB {title.rating:.1f}" if title.votes >= FEW_VOTES else "", scores.text if scores else "")
    rating = ", ".join(part for part in parts if part) or "no rating"
    name = f"{title.label}, originally {title.own_name}" if title.own_name else title.label
    return f"{title.ref} | {name} | {rating} | {outcome or title.state_text}"


def _report(parts: Iterable[tuple[str, list[str]]]) -> str:
    return "\n".join(f"{name}: {'; '.join(items)}." for name, items in parts if items) or "Nothing to request."


def _is_theme(term: Term, kind: Kind) -> bool:
    return kind in term.filters and term.filters[kind].field == "keywords"


def _reference(text: str) -> tuple[Kind, int]:
    try:
        return parse_reference(text)
    except ValueError as error:
        raise InputError(str(error)) from None


def _numbered(page: dict[str, Any]) -> list[int]:
    """The seasons that have episodes, without the specials."""
    return sorted(
        int(season["seasonNumber"])
        for season in page.get("seasons") or []
        if season.get("seasonNumber") and season.get("episodeCount")
    )


def _chosen_seasons(text: str, title: Title, page: dict[str, Any]) -> list[int]:
    every = _numbered(page)
    choice = text.strip().lower().removeprefix("seasons").removeprefix("season").strip()
    if choice in ("", "all"):
        return every
    if choice in ("first", "latest", "last"):
        return [every[0] if choice == "first" else every[-1]]
    chosen: set[int] = set()
    for part in re.split(r"\s*(?:,|and|&)\s*|\s+", re.sub(r"\s*-\s*", "-", choice)):
        match = _SEASONS.fullmatch(part)
        if not match:
            raise InputError(f"'{clean(text, 40)}' is not a choice of seasons. Use all, first, latest, 2 or 1-3.")
        first, last = int(match[1]), int(match[2] or match[1])
        chosen.update(range(min(first, last), max(first, last) + 1))
    unknown = sorted(chosen - set(every))
    if unknown:
        raise InputError(f"{title.label} has seasons {_ranges(every)}, not {_ranges(unknown)}.")
    return sorted(chosen)


def _taken_seasons(page: dict[str, Any]) -> set[int]:
    media = page.get("mediaInfo") or {}
    taken = {int(s["seasonNumber"]) for s in media.get("seasons") or [] if s.get("status") in SEASON_TAKEN}
    for request in media.get("requests") or []:
        if request.get("status") in (1, 2) and not request.get("is4k"):
            taken |= {int(season["seasonNumber"]) for season in request.get("seasons") or []}
    return taken


def _season_summary(page: dict[str, Any]) -> str:
    every, taken = _numbered(page), _taken_seasons(page)
    if not every:
        return "no seasons yet"
    summary = f"{len(every)} season{'s' if len(every) > 1 else ''}, {page.get('numberOfEpisodes') or '?'} episodes"
    there = [season for season in every if season in taken]
    return f"{summary}, seasons {_ranges(there)} in the library or requested" if there else summary


def _ranges(numbers: Iterable[int]) -> str:
    """1, 2, 3, 5 becomes '1-3, 5'."""
    runs: list[list[int]] = []
    for number in sorted(numbers):
        if runs and number == runs[-1][1] + 1:
            runs[-1][1] = number
        else:
            runs.append([number, number])
    return ", ".join(str(first) if first == last else f"{first}-{last}" for first, last in runs)


def _progress(media: dict[str, Any]) -> str:
    files = [item for item in media.get("downloadStatus") or [] if item.get("size")]
    if files:
        size = sum(float(item["size"]) for item in files)
        left = sum(float(item.get("sizeLeft") or 0) for item in files)
        return f"downloading, {100 * (1 - left / size):.0f} % done"
    if media.get("status") in (PARTIAL, AVAILABLE):
        return "in the library" if media["status"] == AVAILABLE else "partly in the library"
    # Without a scan of Radarr and Sonarr, Seerr does not know whether anything is on its way.
    return "approved, not in the library yet"


def _moment(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value)).astimezone(UTC)
    except ValueError:
        return None


def _day(value: Any) -> str:
    moment = _moment(value)
    return f"{moment:%Y-%m-%d}" if moment else "date unknown"
