"""Seerr in memory: the endpoints this server uses, with the answers and refusals of version 3.5.2."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any
from urllib.parse import parse_qsl

import httpx2

Json = dict[str, Any]
API_KEY = "a-key-for-tests"
ADMIN, MEMBER, GUEST = 1, 2, 3

GENRES = {"animation": 16, "comedy": 35, "drama": 18, "family": 10751, "horror": 27, "kids": 10762, "scifi": 10765}
KEYWORDS = {
    1: "christmas",
    2: "burglar",
    3: "time loop",
    4: "weatherman",
    5: "small town",
    6: "zombie",
    7: "nazi zombies",
    8: "super power",
    9: "chemistry",
    10: "teacher",
    11: "christmas tree",
    12: "drugs",
}
# The query parameters Seerr's API description allows. It answers 400 to any other.
PAGED = {"query", "page", "language"}
DISCOVER = {"page", "language", "genre", "keywords", "sortBy", "voteCountGte"}
ALLOWED: dict[str, set[str]] = {
    "/search": PAGED,
    "/search/keyword": {"query", "page"},
    "/search/company": {"query", "page"},
    "/discover/movies": DISCOVER | {"studio", "primaryReleaseDateGte", "primaryReleaseDateLte"},
    "/discover/tv": DISCOVER | {"network", "firstAirDateGte", "firstAirDateLte"},
    "/request": {"take", "skip", "filter", "sort", "requestedBy"},
    "/recommendations": {"page", "language"},
}


@dataclass
class Made:
    """One film or series."""

    kind: str
    number: int
    name: str
    date: str
    rating: float
    votes: int
    genres: tuple[str, ...] = ()
    language: str = "en"
    overview: str = ""
    keywords: tuple[int, ...] = ()
    makers: tuple[int, ...] = ()
    cast: tuple[tuple[int, str], ...] = ()
    director: tuple[int, str] | None = None
    creator: tuple[int, str] | None = None
    seasons: tuple[int, ...] = ()
    status: int | None = None
    taken_seasons: tuple[int, ...] = ()
    original: str = ""
    # A name in another language: the search knows it, its answers do not hold it.
    translated: str = ""
    # As many as the votes, unless it is another number.
    popularity: float | None = None
    # Of IMDb, and of Rotten Tomatoes' critics and audience, as the sites give them; None if they have no such title.
    imdb: float | None = None
    rotten: tuple[int, int] | None = None

    def row(self) -> Json:
        film = self.kind == "movie"
        row: Json = {
            "id": self.number,
            "mediaType": self.kind,
            "title" if film else "name": self.name,
            "originalTitle" if film else "originalName": self.original or self.name,
            "releaseDate" if film else "firstAirDate": self.date,
            "voteAverage": self.rating,
            "voteCount": self.votes,
            "popularity": self.votes if self.popularity is None else self.popularity,
            "genreIds": [GENRES[genre] for genre in self.genres],
            "originalLanguage": self.language,
            "overview": self.overview,
        }
        if self.status:
            row["mediaInfo"] = {"status": self.status, "tmdbId": self.number, "mediaUrl": "http://media.internal/1"}
        return row

    @property
    def makers_named(self) -> tuple[tuple[int, str], ...]:
        return tuple(person for person in (self.director, self.creator) if person)

    def scores(self) -> tuple[int, Json]:
        rotten = (
            {"title": self.name, "criticsScore": self.rotten[0], "audienceScore": self.rotten[1]} if self.rotten else {}
        )
        if self.kind == "tv":
            return (200, rotten) if rotten else (404, {"message": "Rotten Tomatoes ratings not found."})
        imdb = (
            {"title": self.name, "criticsScore": self.imdb, "criticsScoreCount": 900} if self.imdb is not None else {}
        )
        both = {name: part for name, part in (("rt", rotten), ("imdb", imdb)) if part}
        return (200, both) if both else (404, {"message": "No ratings found."})

    def page(self, requests: Sequence[Json]) -> Json:
        page = self.row() | {
            "genres": [{"id": GENRES[genre], "name": genre.title()} for genre in self.genres],
            "keywords": [{"id": number, "name": KEYWORDS[number]} for number in self.keywords],
            "credits": {
                "cast": [{"id": number, "name": name} for number, name in self.cast],
                "crew": [{"id": self.director[0], "name": self.director[1], "job": "Director"}]
                if self.director
                else [],
            },
            "productionCompanies" if self.kind == "movie" else "networks": [{"id": maker} for maker in self.makers],
        }
        del page["genreIds"]
        if self.kind == "movie":
            page["runtime"] = 101
        else:
            page["seasons"] = [{"seasonNumber": 0, "episodeCount": 3}] + [
                {"seasonNumber": number, "episodeCount": 8} for number in self.seasons
            ]
            page["numberOfEpisodes"] = 8 * len(self.seasons)
            page["createdBy"] = [{"id": self.creator[0], "name": self.creator[1]}] if self.creator else []
        if self.status or requests:
            page["mediaInfo"] = {
                "status": self.status or (requests[-1]["media"]["status"] if requests else 1),
                "tmdbId": self.number,
                "seasons": [{"seasonNumber": number, "status": 5} for number in self.taken_seasons],
                "requests": list(requests),
                "serviceUrl": "http://service.internal/1",
            }
        return page


HOME_ALONE = Made(
    "movie",
    771,
    "Home Alone",
    "1990-11-16",
    7.5,
    11000,
    ("comedy", "family"),
    overview="Kevin is left at home when his family leaves for Christmas, and fights two thieves.",
    keywords=(1, 2),
    makers=(25,),
    cast=((500, "Macaulay Culkin"), (501, "Joe Pesci")),
    director=(502, "Chris Columbus"),
    translated="Alene hjemme",
    imdb=7.8,
    rotten=(66, 81),
)
KLAUS = Made(
    "movie",
    508965,
    "Klaus",
    "2019-11-08",
    8.2,
    4200,
    ("animation", "family"),
    overview="A postman befriends a toymaker, and Christmas begins.",
    keywords=(1,),
    makers=(178464,),
    status=5,
    imdb=8.2,
    rotten=(95, 96),
)
OBSCURE = Made("movie", 900, "Tiny Christmas", "2001-12-01", 10.0, 3, ("family",), keywords=(1,))
BLOCKED = Made("movie", 901, "Blocked Christmas", "2002-12-01", 9.9, 9000, ("family",), keywords=(1,), status=6)
GROUNDHOG = Made(
    "movie",
    137,
    "Groundhog Day",
    "1993-02-11",
    7.6,
    8200,
    ("comedy",),
    overview="A weather man lives the same day over and over in a small town.",
    keywords=(3, 4, 5),
    cast=((510, "Bill Murray"),),
)
LION_KING = Made("movie", 8587, "The Lion King", "1994-06-24", 8.2, 19000, ("animation", "family"), makers=(2,))
MULAN = Made("movie", 10674, "Mulan", "1998-06-19", 7.9, 9900, ("animation", "family"), makers=(3166,))
TROLL = Made(
    "movie",
    46146,
    "Trollhunter",
    "2010-10-29",
    6.7,
    1100,
    ("horror",),
    "no",
    "Students film a troll.",
    original="Trolljegeren",
)
ELF = Made("movie", 10719, "Elf", "2003-10-09", 6.7, 4400, ("comedy",), keywords=(1,), cast=((520, "Will Ferrell"),))
OTHER_ELF = Made("movie", 902, "Elf", "1966-10-09", 5.0, 12, ("comedy",))
BREAKING_BAD = Made(
    "tv",
    1396,
    "Breaking Bad",
    "2008-01-20",
    8.9,
    15000,
    ("drama",),
    overview="A teacher with cancer makes drugs.",
    keywords=(10, 12),
    makers=(174,),
    creator=(530, "Vince Gilligan"),
    seasons=(1, 2, 3, 4, 5),
    rotten=(96, 97),
)
WALKING_DEAD = Made(
    "tv",
    1402,
    "The Walking Dead",
    "2010-10-31",
    8.1,
    16000,
    ("drama",),
    keywords=(6,),
    makers=(174,),
    seasons=(1, 2, 3),
    status=4,
    taken_seasons=(1,),
)
UNKNOWN = Made("movie", 904, "Walking Dead", "1999-01-01", 5.0, 2)
UNAIRED = Made("tv", 903, "Not Yet", "2031-01-01", 0.0, 0)
CATALOGUE = (
    HOME_ALONE,
    KLAUS,
    OBSCURE,
    BLOCKED,
    GROUNDHOG,
    LION_KING,
    MULAN,
    TROLL,
    ELF,
    OTHER_ELF,
    BREAKING_BAD,
    WALKING_DEAD,
    UNKNOWN,
    UNAIRED,
)

SORTS = {
    "vote_count.desc": lambda made: -made.votes,
    "vote_average.desc": lambda made: -made.rating,
    "popularity.desc": lambda made: -made.row()["popularity"],
    "primary_release_date.desc": lambda made: "".join(chr(255 - ord(char)) for char in made.date),
    "first_air_date.desc": lambda made: "".join(chr(255 - ord(char)) for char in made.date),
}


@dataclass
class FakeSeerr:
    titles: dict[tuple[str, int], Made] = field(default_factory=lambda: {(m.kind, m.number): m for m in CATALOGUE})
    permissions: dict[int, int] = field(default_factory=lambda: {ADMIN: 2, MEMBER: 160, GUEST: 32})
    # Films and seasons left; None means no quota.
    left: dict[int, dict[str, int] | None] = field(
        default_factory=lambda: {ADMIN: None, MEMBER: {"movie": 3, "tv": 5}, GUEST: None}
    )
    # Discover Language in its settings, such as "en|no". Empty keeps every language.
    languages: str = ""
    requests: list[Json] = field(default_factory=list)
    calls: list[tuple[str, str]] = field(default_factory=list)
    # Answers to give instead of the usual one, by path, or "POST /request": a status, or an exception to raise.
    # None stands for the usual answer, so that a later call can be the one that fails.
    faults: dict[str, list[int | Exception | None]] = field(default_factory=dict)
    # What another copy of this server requests as the same user, right after the next request here.
    meanwhile: list[Json] = field(default_factory=list)

    def transport(self) -> httpx2.MockTransport:
        def handle(request: httpx2.Request) -> httpx2.Response:
            path, raw = request.url.path, request.url.query.decode()
            status, data = self.answer(request.method, path, raw, request.headers, request.content)
            return httpx2.Response(status, json=data)

        return httpx2.MockTransport(handle)

    def paths(self, method: str = "GET") -> list[str]:
        return [path for used, path in self.calls if used == method]

    def answer(self, method: str, path: str, raw: str, headers: Mapping[str, str], body: bytes) -> tuple[int, Any]:
        path = path.removeprefix("/api/v1")
        self.calls.append((method, f"{path}?{raw}" if raw else path))
        if faults := self.faults.get(path if method == "GET" else f"{method} {path}"):
            fault = faults.pop(0)
            if isinstance(fault, Exception):
                raise fault
            if fault is not None:
                return fault, {"message": "a planned fault"}
        if path == "/status":
            return 200, {"version": "3.5.2"}
        user = int(headers.get("x-api-user") or ADMIN)
        if headers.get("x-api-key") != API_KEY or user not in self.permissions:
            return 403, {"message": "You do not have permission to access this endpoint"}
        allowed = ALLOWED.get("/recommendations" if path.endswith("/recommendations") else path, set())
        query = dict(parse_qsl(raw, keep_blank_values=True))
        if re.search(r"[,:|/ ]", raw) or not set(query) <= allowed:
            return 400, {"message": "request/query must not have reserved characters or unknown parameters"}
        if method == "POST":
            return self._create(user, json.loads(body))
        return self._read(path, query, user)

    def _read(self, path: str, query: dict[str, str], user: int) -> tuple[int, Any]:
        if path == "/auth/me":
            return 200, {"id": user, "permissions": self.permissions[user], "email": "someone@example.com"}
        if path == f"/user/{user}/quota":
            left = self.left[user]
            if left is None:
                return 200, {"movie": {"limit": 0}, "tv": {"limit": 0}}
            return 200, {
                kind: {"limit": 10, "days": 7, "used": 10 - rest, "remaining": rest} for kind, rest in left.items()
            }
        if path == "/request":
            rows = [row for row in reversed(self.requests) if row["requestedBy"]["id"] == int(query["requestedBy"])]
            return 200, {"results": rows[: int(query["take"])]}
        if path == "/search/keyword":
            stem = query["query"].lower().rstrip("s")
            found = [{"id": number, "name": name} for number, name in KEYWORDS.items() if stem in name]
            return 200, {"results": sorted(found, key=lambda keyword: -int(str(keyword["id"])))}
        if path == "/search/company":
            return 200, {"results": [{"id": 777, "name": "Laika"}] if "laika" in query["query"].lower() else []}
        if path == "/search":
            return 200, {"results": self._search(query["query"].lower())}
        if path in ("/discover/movies", "/discover/tv"):
            return 200, self._discover("movie" if path.endswith("movies") else "tv", query)
        if match := re.fullmatch(r"/person/(\d+)/combined_credits", path):
            return 200, self._credits(int(match[1]))
        if match := re.fullmatch(r"/(movie)/(\d+)/ratingscombined|/(tv)/(\d+)/ratings", path):
            kind, number = [part for part in match.groups() if part]
            return self.titles[(kind, int(number))].scores()
        if match := re.fullmatch(r"/(movie|tv)/(\d+)(/recommendations)?", path):
            made = self.titles.get((match[1], int(match[2])))
            if not made:
                return 500, {"message": f"Unable to retrieve {match[1]}."}
            if match[3]:
                others = [m.row() for m in self.titles.values() if m.kind == made.kind and m is not made]
                return 200, {"results": others}
            return 200, made.page([row for row in self.requests if row["media"]["tmdbId"] == made.number])
        return 404, {"message": "not found"}

    def _search(self, text: str) -> list[Json]:
        text, _, year = text.partition(" year:")
        rows = [
            made.row()
            for made in self.titles.values()
            if any(text in name.lower() for name in (made.name, made.original, made.translated))
            and (not year or made.date[:4] == year)
        ]
        # The real search puts the best match anywhere in the list.
        rows.reverse()
        people = {number: name for made in self.titles.values() for number, name in (*made.cast, *made.makers_named)}
        for number, name in people.items():
            if text in name.lower():
                known = [m.row() for m in self.titles.values() if (number, name) in (*m.cast, *m.makers_named)]
                rows.append({"id": number, "mediaType": "person", "name": name, "knownFor": known})
        return rows

    def _discover(self, kind: str, query: dict[str, str]) -> Json:
        def one_of(name: str, has: Sequence[int]) -> bool:
            wanted = query.get(name, "")
            if "|" in wanted:
                return any(int(number) in has for number in wanted.split("|"))
            return all(int(number) in has for number in wanted.split(",") if number)

        first, last = (
            ("primaryReleaseDateGte", "primaryReleaseDateLte")
            if kind == "movie"
            else ("firstAirDateGte", "firstAirDateLte")
        )
        languages = query.get("language") or self.languages or "all"
        found = [
            made
            for made in self.titles.values()
            if made.kind == kind
            and one_of("genre", [GENRES[genre] for genre in made.genres])
            and one_of("keywords", made.keywords)
            and (int(query.get("studio") or query.get("network") or 0) in (0, *made.makers))
            and (languages == "all" or made.language in languages.split("|"))
            and query.get(first, "") <= made.date <= query.get(last, "9999")
            and made.votes >= int(query.get("voteCountGte", 0))
        ]
        found.sort(key=SORTS[query["sortBy"]])
        start = 20 * (int(query["page"]) - 1)
        return {"results": [made.row() for made in found[start : start + 20]], "totalResults": len(found)}

    def _credits(self, person: int) -> Json:
        cast = [m.row() | {"character": "Someone"} for m in self.titles.values() if person in dict(m.cast)]
        cast += [ELF.row() | {"character": "Himself"}] if person == 510 else []
        crew = [
            made.row() | {"job": "Director" if made.kind == "movie" else "Creator"}
            for made in self.titles.values()
            if person in dict(made.makers_named)
        ]
        return {"cast": cast, "crew": crew}

    def _create(self, user: int, body: Json) -> tuple[int, Any]:
        kind, number = body["mediaType"], int(body["mediaId"])
        made, allowed, left = self.titles[(kind, number)], self.permissions[user], self.left[user]
        cost = len(body["seasons"]) if kind == "tv" else 1
        if not allowed & (2 | 32):
            return 403, {"message": "You do not have permission to make this request."}
        if made.status == 6:
            return 403, {"message": "This media is blocklisted."}
        if left is not None and left[kind] < cost:
            return 403, {"message": f"{'Movie' if kind == 'movie' else 'Series'} Quota exceeded."}
        if kind == "movie" and any(row["media"]["tmdbId"] == number for row in self.requests):
            return 409, {"message": "Request for this media already exists."}
        if left is not None:
            left[kind] -= cost
        row: Json = {
            "id": len(self.requests) + 1,
            "type": kind,
            "status": 2 if allowed & (2 | 128) else 1,
            "createdAt": datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "media": {"tmdbId": number, "status": 3},
            "seasons": [{"seasonNumber": season} for season in body.get("seasons", [])],
            "requestedBy": {"id": user},
        }
        self.requests.append(row)
        while self.meanwhile:
            self._create(user, self.meanwhile.pop(0))
        return 201, row


@contextmanager
def served(fake: FakeSeerr) -> Iterator[str]:
    """The same Seerr on a loopback port, for tests that start the program itself."""

    class Handler(BaseHTTPRequestHandler):
        def _reply(self) -> None:
            path, _, raw = self.path.partition("?")
            body = self.rfile.read(int(self.headers.get("content-length") or 0))
            headers = {name.lower(): value for name, value in self.headers.items()}
            status, data = fake.answer(self.command, path, raw, headers, body)
            text = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(text)))
            self.end_headers()
            self.wfile.write(text)

        do_GET = do_POST = _reply  # noqa: N815

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
