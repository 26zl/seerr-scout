"""Films and series as the tools show them, and the references passed between tools."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from .ranking import words

Kind = Literal["movie", "tv"]
KINDS: tuple[Kind, ...] = ("movie", "tv")

# Seerr's media status. It has more values, and to a reader they all mean "not in the library".
PENDING, PROCESSING, PARTIAL, AVAILABLE, BLOCKLISTED = 2, 3, 4, 5, 6
STATE_TEXT = {
    PENDING: "requested, waiting for approval",
    PROCESSING: "requested, not here yet",
    PARTIAL: "partly in the library",
    AVAILABLE: "in the library",
    BLOCKLISTED: "blocklisted",
}

_REFERENCE = re.compile(r"\s*(movie|film|tv|series|show)\s*[:/ ]\s*(\d{1,9})\s*", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class Title:
    kind: Kind
    tmdb_id: int
    name: str
    year: int | None
    rating: float
    votes: int
    overview: str
    genres: frozenset[int]
    language: str
    state: int
    original: str = ""
    # As TMDB writes it, 1990-11-16, or empty.
    date: str = ""
    popularity: float = 0.0

    @classmethod
    def parse(cls, raw: Mapping[str, Any], kind: Kind) -> Title:
        """Read a search result, a credit or a details page; they share these fields."""
        date = str(raw.get("releaseDate") or raw.get("firstAirDate") or "")
        genres = raw.get("genreIds") or [genre.get("id") for genre in raw.get("genres") or []]
        return cls(
            kind=kind,
            tmdb_id=int(raw["id"]),
            name=clean(raw.get("title") or raw.get("name") or "Untitled", 120),
            year=int(date[:4]) if date[:4].isdigit() else None,
            rating=float(raw.get("voteAverage") or 0),
            votes=int(raw.get("voteCount") or 0),
            overview=clean(raw.get("overview") or "", 1000),
            genres=frozenset(int(genre) for genre in genres if genre),
            language=str(raw.get("originalLanguage") or ""),
            state=int((raw.get("mediaInfo") or {}).get("status") or 0),
            original=clean(raw.get("originalTitle") or raw.get("originalName") or "", 120),
            date=date,
            popularity=float(raw.get("popularity") or 0),
        )

    @property
    def ref(self) -> str:
        return f"{self.kind}:{self.tmdb_id}"

    @property
    def label(self) -> str:
        return f"{self.name} ({self.year})" if self.year else self.name

    @property
    def own_name(self) -> str:
        """The original name, if it is another one and in the Latin alphabet."""
        letters = [char for char in self.original if char.isalpha()]
        latin = all(unicodedata.name(char, "").startswith("LATIN") for char in letters)
        return self.original if letters and latin and words(self.original) != words(self.name) else ""

    @property
    def state_text(self) -> str:
        return STATE_TEXT.get(self.state, "not in the library")

    @property
    def missing(self) -> bool:
        return self.state not in STATE_TEXT


@dataclass(frozen=True, slots=True)
class Scores:
    """What IMDb (of ten) and Rotten Tomatoes (per cent) say, as Seerr passes it on. 0 where it has nothing."""

    imdb: float = 0
    critics: int = 0
    audience: int = 0

    @classmethod
    def parse(cls, raw: Mapping[str, Any], kind: Kind) -> Scores:
        """Of a film Seerr tells both, of a series only what Rotten Tomatoes says."""
        rotten = raw.get("rt") if kind == "movie" else raw
        return cls(
            imdb=_number(raw.get("imdb"), "criticsScore"),
            critics=round(_number(rotten, "criticsScore")),
            audience=round(_number(rotten, "audienceScore")),
        )

    @property
    def text(self) -> str:
        rotten = f"{self.critics}%" if self.critics else f"audience {self.audience}%" if self.audience else ""
        parts = (f"IMDb {self.imdb:.1f}" if self.imdb else "", f"Rotten Tomatoes {rotten}" if rotten else "")
        return ", ".join(part for part in parts if part)


def _number(part: Any, name: str) -> float:
    value = part.get(name) if isinstance(part, dict) else None
    return float(value) if isinstance(value, int | float) and 0 < value <= 100 else 0


def parse_reference(text: str) -> tuple[Kind, int]:
    match = _REFERENCE.fullmatch(text)
    if not match:
        raise ValueError(f"'{clean(text, 40)}' is not an id from this server; ids look like movie:771 or tv:1396")
    return ("movie" if match[1].lower() in ("movie", "film") else "tv"), int(match[2])


def clean(text: object, limit: int) -> str:
    """One line of plain text. Anyone can edit TMDB, so its text is never passed on raw."""
    visible = "".join(
        " " if unicodedata.category(char) in ("Cc", "Zl", "Zp") else char
        for char in str(text)
        if unicodedata.category(char) not in ("Cf", "Co", "Cs")
    )
    line = " ".join(visible.split())
    if len(line) <= limit:
        return line
    return line[: limit - 1].rsplit(" ", 1)[0].rstrip(" ,.;:") + "…"
