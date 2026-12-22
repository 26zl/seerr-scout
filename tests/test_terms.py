from __future__ import annotations

import pytest
from fake_seerr import FakeSeerr

from seerr_scout.terms import GENRE_NAMES, GENRES, Filter, Terms

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    ("text", "years"),
    [("80s", (1980, 1989)), ("the 1990's", (1990, 1999)), ("2010s", (2010, 2019)), ("20s", (2020, 2029)),
     ("'80s", (1980, 1989)), ("the \u201980s", (1980, 1989)), ("80\u2019s", (1980, 1989)),
     ("1994", (1994, 1994)), ("2005-1999", (1999, 2005)), ("1990 to 1995", (1990, 1995))],
)  # fmt: skip
async def test_years_and_decades(terms: Terms, text: str, years: tuple[int, int]) -> None:
    assert (await terms.resolve(text, ["movie"])).years == years


async def test_genres_differ_between_films_and_series(terms: Terms) -> None:
    assert (await terms.resolve("Comedies", ["movie"])).filters["movie"] == Filter("genre", (35,))
    assert (await terms.resolve("sci-fi", ["movie", "tv"])).filters == {
        "movie": Filter("genre", (878,)),
        "tv": Filter("genre", (10765,)),
    }
    assert (await terms.resolve("romantic comedy", ["movie"])).filters["movie"].ids == (10749, 35)


async def test_a_genre_series_do_not_have_becomes_a_theme(terms: Terms, fake: FakeSeerr) -> None:
    term = await terms.resolve("horror", ["tv"])
    assert term.meaning == "horror (genre)"
    assert "/search/keyword?query=horror&page=1" in fake.paths()


async def test_studios_and_networks(terms: Terms) -> None:
    assert (await terms.resolve("Disney", ["movie"])).filters["movie"].queries == [
        {"studio": 2}, {"studio": 3166}, {"studio": 6125},
    ]  # fmt: skip
    assert (await terms.resolve("AMC", ["tv"])).filters["tv"] == Filter("network", (174,))
    assert (await terms.resolve("Laika", ["movie"])).filters["movie"] == Filter("studio", (777,))


async def test_a_company_found_by_search_is_no_clue(terms: Terms) -> None:
    assert not (await terms.resolve("Laika", ["movie"], makers=False)).known
    assert (await terms.resolve("studio:Laika", ["movie"], makers=False)).known


async def test_languages(terms: Terms) -> None:
    assert (await terms.resolve("Norwegian films", ["movie"])).language == "no"


async def test_people_are_found_by_full_name_or_a_famous_last_name(terms: Terms) -> None:
    assert (await terms.resolve("Macaulay Culkin", ["movie"])).person == 500
    assert (await terms.resolve("Culkin", ["movie"])).person == 500
    assert (await terms.resolve("Macaulay", ["movie"])).person is None


async def test_plurals_and_joined_words_find_their_keyword(terms: Terms) -> None:
    assert (await terms.resolve("zombies", ["tv"])).filters["tv"].ids == (6,)
    assert (await terms.resolve("super powers", ["tv"])).filters["tv"].ids == (8,)
    assert (await terms.resolve("christmas", ["movie"])).near == (11,)


async def test_words_inside_a_longer_keyword_are_a_last_resort(terms: Terms) -> None:
    term = await terms.resolve("nazi", ["movie"])
    assert (term.meaning, term.filters["movie"].ids) == ("nazi (part of a theme)", (7,))


async def test_a_prefix_forces_the_meaning(terms: Terms) -> None:
    assert (await terms.resolve("theme:christmas", ["movie"])).filters["movie"].field == "keywords"
    assert not (await terms.resolve("genre:christmas", ["movie"])).known
    assert (await terms.resolve("person:Culkin", ["movie"])).person == 500


async def test_an_unknown_word_stays_unknown(terms: Terms) -> None:
    assert not (await terms.resolve("qwertyuiop", ["movie", "tv"])).known


async def test_a_colon_does_not_become_an_id_lookup(terms: Terms, fake: FakeSeerr) -> None:
    await terms.resolve("tmdb:771", ["movie"])
    assert all("%3A" not in path for path in fake.paths())


def test_every_genre_alias_is_a_genre() -> None:
    assert {genre for names in GENRE_NAMES.values() for genre in names} <= set(GENRES)
