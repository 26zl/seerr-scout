"""The one tool that changes something."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace

import httpx2
import pytest
from fake_seerr import ADMIN, API_KEY, GUEST, MEMBER, FakeSeerr, Made

from seerr_scout.config import Config
from seerr_scout.scout import InputError, Scout
from seerr_scout.seerr import Seerr, SeerrError

pytestmark = pytest.mark.anyio


LONG_AGO = "2026-01-02T03:04:05.000Z"


def filed(fake: FakeSeerr) -> list[tuple[int, list[int]]]:
    """What reached Seerr: ids and seasons."""
    return [(row["media"]["tmdbId"], [s["seasonNumber"] for s in row["seasons"]]) for row in fake.requests]


async def test_films_are_requested_as_the_chosen_user(scout: Scout, fake: FakeSeerr) -> None:
    text = await scout.request(["movie:771", "movie:137"])
    assert text == (
        "Requested: Home Alone (1990) (approved); Groundhog Day (1993) (approved).\n"
        "Quota left: 1 of 10 films and 5 of 10 seasons."
    )
    assert filed(fake) == [(771, []), (137, [])]
    assert {row["requestedBy"]["id"] for row in fake.requests} == {MEMBER}


async def test_what_is_there_requested_or_blocklisted_is_skipped(scout: Scout, fake: FakeSeerr) -> None:
    text = await scout.request(["movie:508965", "movie:901", "movie:771", "movie:771"])
    assert "Skipped: Klaus (2019): in the library; Blocked Christmas (2002): blocklisted in Seerr." in text
    assert filed(fake) == [(771, [])]


async def test_a_second_call_requests_nothing_again(scout: Scout, fake: FakeSeerr) -> None:
    await scout.request(["tv:1396"], "1-2")
    text = await scout.request(["tv:1396"], "1-2")
    assert text == "Skipped: Breaking Bad (2008): already in the library or requested."
    assert filed(fake) == [(1396, [1, 2])]


@pytest.mark.parametrize(
    ("choice", "seasons"),
    [("all", [1, 2, 3, 4, 5]), ("", [1, 2, 3, 4, 5]), ("first", [1]), ("latest", [5]), ("2", [2]),
     ("Season 3", [3]), ("1-3", [1, 2, 3]), ("1 - 3, 5", [1, 2, 3, 5]), ("1, 4 and 5", [1, 4, 5]), ("3-2", [2, 3])],
)  # fmt: skip
async def test_a_choice_of_seasons(scout: Scout, fake: FakeSeerr, choice: str, seasons: list[int]) -> None:
    await scout.request(["tv:1396"], choice)
    assert filed(fake) == [(1396, seasons)]


async def test_only_missing_seasons_are_requested(scout: Scout, fake: FakeSeerr) -> None:
    assert "The Walking Dead (2010), seasons 2-3 (approved)" in await scout.request(["tv:1402"])
    assert filed(fake) == [(1402, [2, 3])]


@pytest.mark.parametrize("choice", ["none", "0", "9", "1-9", "s1", "-1"])
async def test_a_bad_choice_requests_nothing(scout: Scout, fake: FakeSeerr, choice: str) -> None:
    with pytest.raises(InputError, match=r"^Nothing was requested\."):
        await scout.request(["movie:771", "tv:1396"], choice)
    assert filed(fake) == []


async def test_a_series_without_seasons_is_skipped(scout: Scout, fake: FakeSeerr) -> None:
    text = await scout.request(["tv:903", "movie:771"])
    assert "Skipped: Not Yet (2031): no seasons to request yet." in text
    assert filed(fake) == [(771, [])]


async def test_the_limit_per_call_stops_everything(seerr: Seerr, config: Config, fake: FakeSeerr) -> None:
    scout = Scout(seerr, replace(config, max_per_call=5))
    with pytest.raises(InputError, match=r"^Nothing was requested\. That is 6 films and seasons") as caught:
        await scout.request(["tv:1396", "movie:771"])
    assert "Breaking Bad (2008): 5 seasons" in str(caught.value)
    assert filed(fake) == []


async def test_the_limit_per_day_counts_films_and_seasons(seerr: Seerr, config: Config, fake: FakeSeerr) -> None:
    limited = replace(config, max_per_day=3)
    await Scout(seerr, limited).request(["tv:1396"], "1-2")
    # A new session over stdio is a new process, and has to find the count again.
    scout = Scout(seerr, limited)
    with pytest.raises(InputError, match=r"That is 2 films and seasons; .* 3 in 24 hours, and has 1 left"):
        await scout.request(["movie:771", "movie:137"])
    await scout.request(["movie:771"])
    with pytest.raises(InputError, match="has 0 left"):
        await scout.request(["movie:137"])
    fake.requests[0]["createdAt"] = LONG_AGO
    await scout.request(["movie:137"])
    assert filed(fake) == [(1396, [1, 2]), (771, []), (137, [])]


async def test_requests_of_an_unknown_age_count_as_recent(seerr: Seerr, config: Config, fake: FakeSeerr) -> None:
    scout = Scout(seerr, replace(config, max_per_day=1))
    await scout.request(["movie:771"])
    fake.requests[0]["createdAt"] = None
    with pytest.raises(InputError, match="has 0 left"):
        await scout.request(["movie:137"])


async def test_nothing_is_requested_when_the_count_cannot_be_read(scout: Scout, fake: FakeSeerr) -> None:
    fake.faults["/request"] = [500, 500]
    with pytest.raises(SeerrError, match=r"^Nothing was requested\. Seerr answered with an error \(500\)$"):
        await scout.request(["movie:771"])
    assert fake.paths("POST") == []


async def test_calls_at_the_same_time_cannot_pass_the_limit(seerr: Seerr, config: Config, fake: FakeSeerr) -> None:
    scout = Scout(seerr, replace(config, max_per_day=1))
    results = await asyncio.gather(scout.request(["movie:771"]), scout.request(["movie:137"]), return_exceptions=True)
    assert [type(result) for result in results] == [str, InputError]
    assert len(filed(fake)) == 1


async def test_what_another_copy_requests_meanwhile_counts(seerr: Seerr, config: Config, fake: FakeSeerr) -> None:
    scout = Scout(seerr, replace(config, max_per_day=2))
    fake.meanwhile = [{"mediaType": "movie", "mediaId": 8587}]
    assert await scout.request(["movie:771", "movie:137"]) == (
        "Requested: Home Alone (1990) (approved).\n"
        "Not requested: Groundhog Day (1993): this server's limit is reached.\n"
        "Quota left: 1 of 10 films and 5 of 10 seasons."
    )
    assert filed(fake) == [(771, []), (8587, [])]


async def test_a_list_counts_what_another_copy_requests_meanwhile(
    seerr: Seerr, config: Config, fake: FakeSeerr
) -> None:
    scout = Scout(seerr, replace(config, max_per_day=2))
    fake.meanwhile = [{"mediaType": "movie", "mediaId": 8587}]
    text = await scout.request_top(["christmas"], "movie", "best", 10)
    assert "Home Alone (1990) | TMDB 7.5, IMDb 7.8, Rotten Tomatoes 66% | requested now (approved)" in text
    assert "movie:10719 | Elf (2003) | TMDB 6.7 | not requested: this server's limit is reached" in text
    assert "Requested just now: 1 title." in text
    assert filed(fake) == [(771, []), (8587, [])]


async def test_the_rest_is_not_tried_when_the_count_cannot_be_read_again(scout: Scout, fake: FakeSeerr) -> None:
    fake.faults["/request"] = [None, 500, 500]
    assert await scout.request(["movie:771", "movie:137", "movie:8587"]) == (
        "Requested: Home Alone (1990) (approved).\n"
        "Not requested: Groundhog Day (1993): not tried, because Seerr stopped answering; "
        "The Lion King (1994): not tried, because Seerr stopped answering.\n"
        "Quota left: 2 of 10 films and 5 of 10 seasons."
    )
    assert filed(fake) == [(771, [])]


async def test_a_dry_run_changes_nothing(seerr: Seerr, config: Config, fake: FakeSeerr) -> None:
    text = await Scout(seerr, replace(config, requests="dry-run")).request(["movie:771", "tv:1402", "movie:508965"])
    assert (
        "Dry run, nothing was requested. It would request: Home Alone (1990); The Walking Dead (2010), seasons 2-3."
        in text
    )
    assert "Skipped: Klaus (2019): in the library." in text
    assert fake.paths("POST") == []


async def test_a_full_quota_stops_that_media_type_only(scout: Scout, fake: FakeSeerr) -> None:
    fake.left[MEMBER] = {"movie": 1, "tv": 5}
    text = await scout.request(["movie:771", "movie:137", "movie:8587", "tv:1396"], "first")
    assert "Requested: Home Alone (1990) (approved); Breaking Bad (2008), season 1 (approved)." in text
    assert (
        "Not requested: Groundhog Day (1993): Movie Quota exceeded; The Lion King (1994): the quota is used up." in text
    )
    assert len(fake.paths("POST")) == 3


async def test_a_quota_without_room_for_a_whole_series_may_have_room_for_one(scout: Scout, fake: FakeSeerr) -> None:
    fake.left[MEMBER] = {"movie": 1, "tv": 2}
    text = await scout.request(["tv:1396", "tv:1402"])
    assert text == (
        "Requested: The Walking Dead (2010), seasons 2-3 (approved).\n"
        "Not requested: Breaking Bad (2008), seasons 1-5: Series Quota exceeded.\n"
        "Quota left: 1 of 10 films and 0 of 10 seasons."
    )


async def test_a_quota_that_stopped_everything_is_shown(scout: Scout, fake: FakeSeerr) -> None:
    fake.left[MEMBER] = {"movie": 1, "tv": 2}
    text = await scout.request(["tv:1396"])
    assert text.endswith("Series Quota exceeded.\nQuota left: 1 of 10 films and 2 of 10 seasons.")


async def test_a_lost_connection_stops_the_rest(scout: Scout, fake: FakeSeerr) -> None:
    fake.faults["POST /request"] = [httpx2.ReadTimeout("slow")]
    assert await scout.request(["movie:771", "movie:137"]) == (
        "Perhaps requested: Home Alone (1990): Seerr stopped answering; look there.\n"
        "Not requested: Groundhog Day (1993): not tried, because Seerr stopped answering."
    )
    assert len(fake.paths("POST")) == 1


async def test_a_lost_connection_in_a_list_leaves_it_open(scout: Scout, fake: FakeSeerr) -> None:
    fake.faults["POST /request"] = [httpx2.ReadTimeout("slow")]
    text = await scout.request_top(["christmas"], "movie", "best", 10)
    assert "Rotten Tomatoes 66% | perhaps requested: Seerr stopped answering; look there" in text
    assert text.endswith("Requested just now: nothing.\nOne more may have been requested; look in Seerr.")


async def test_an_error_on_one_title_does_not_stop_the_rest(scout: Scout, fake: FakeSeerr) -> None:
    fake.faults["POST /request"] = [500]
    text = await scout.request(["movie:771", "movie:137"])
    assert "Requested: Groundhog Day (1993) (approved)." in text
    assert "Not requested: Home Alone (1990): Seerr answered with an error (500)." in text


async def test_nothing_left_to_request(scout: Scout, fake: FakeSeerr) -> None:
    fake.faults["POST /request"] = [202]
    assert await scout.request(["movie:771"]) == "Not requested: Home Alone (1990): nothing left to request."


async def test_a_user_who_may_not_request_and_one_who_needs_approval(fake: FakeSeerr, config: Config) -> None:
    fake.permissions[ADMIN] = 0
    for user, expected in ((ADMIN, "do not have permission"), (GUEST, "waiting for approval")):
        client = Seerr("http://seerr.test", API_KEY, user, transport=fake.transport())
        assert expected in await Scout(client, config).request(["movie:771"])
        await client.close()


async def test_a_title_that_cannot_be_read_stops_the_call(scout: Scout, fake: FakeSeerr) -> None:
    with pytest.raises(SeerrError, match=r"^Nothing was requested\. Could not read movie:5; is the id right\?"):
        await scout.request(["movie:771", "movie:5"])
    assert filed(fake) == []


async def test_a_missing_quota_does_not_hide_the_result(scout: Scout, fake: FakeSeerr) -> None:
    fake.faults[f"/user/{MEMBER}/quota"] = [500, 500]
    assert await scout.request(["movie:771"]) == "Requested: Home Alone (1990) (approved)."


async def test_a_list_is_found_and_requested_in_one_step(scout: Scout, fake: FakeSeerr) -> None:
    assert await scout.request_top(["christmas"], "movie", "best", 10) == "\n".join([
        "Best films for christmas (theme), by TMDB rating and votes:",
        "movie:508965 | Klaus (2019) | TMDB 8.2, IMDb 8.2, Rotten Tomatoes 95% | in the library",
        "movie:771 | Home Alone (1990) | TMDB 7.5, IMDb 7.8, Rotten Tomatoes 66% | requested now (approved)",
        "movie:10719 | Elf (2003) | TMDB 6.7 | requested now (approved)",
        "movie:900 | Tiny Christmas (2001) | no rating | requested now (approved)",
        "Requested just now: 3 titles.",
        "Quota left: 0 of 10 films and 5 of 10 seasons.",
    ])  # fmt: skip
    assert filed(fake) == [(771, []), (10719, []), (900, [])]
    again = await scout.request_top(["christmas"], "movie", "best", 10)
    assert again.endswith("\nRequested just now: nothing.")
    assert "requested now" not in again
    assert len(filed(fake)) == 3


@pytest.mark.parametrize(
    ("about", "heading"),
    [
        ([], "Best films, by TMDB rating and votes:"),
        (["best movies", "all time"], "Best films, by TMDB rating and votes:"),
        (
            ["christmas", "qwertyuiop"],
            "Best films for christmas (theme) (ignored, not known: qwertyuiop), by TMDB rating and votes:",
        ),
    ],
)
async def test_a_list_that_is_not_understood_in_full_is_only_shown(
    scout: Scout, fake: FakeSeerr, about: list[str], heading: str
) -> None:
    lines = (await scout.request_top(about, "movie", "best", 10)).splitlines()
    assert lines[0] == heading
    assert lines[-1].startswith("Nothing has been requested yet. If the person asks for them, call request_titles with")
    assert fake.paths("POST") == []


async def test_a_list_requests_nothing_outside_the_languages_chosen_in_seerr(scout: Scout, fake: FakeSeerr) -> None:
    fake.titles[("movie", 970)] = Made("movie", 970, "Le Sapin", "2022-12-01", 8.5, 6000, (), "fr", keywords=(1,))
    fake.languages, fake.left[MEMBER] = "en", None
    assert "Le Sapin" not in await scout.request_top(["christmas"], "movie", "best", 10)
    assert filed(fake) == [(771, []), (10719, []), (900, [])]
    # Asked for by name it is another matter.
    assert await scout.request(["movie:970"]) == "Requested: Le Sapin (2022) (approved)."


async def test_a_list_of_series_starts_with_the_first_season(scout: Scout, fake: FakeSeerr) -> None:
    text = await scout.request_top(["amc"], "tv", "best", 10)
    assert "tv:1396 | Breaking Bad (2008) | TMDB 8.9, Rotten Tomatoes 96% | season 1 requested now (approved)" in text
    assert "tv:1402 | The Walking Dead (2010) | TMDB 8.1 | already in the library or requested" in text
    assert "Requested just now: 1 title.\nOf each series only the first season. For more, call request_titles." in text
    assert filed(fake) == [(1396, [1])]


async def test_a_list_is_requested_as_far_as_the_limits_go(seerr: Seerr, config: Config, fake: FakeSeerr) -> None:
    scout = Scout(seerr, replace(config, max_per_call=1, max_per_day=2))
    first = await scout.request_top(["christmas"], "movie", "best", 10)
    assert "movie:771 | Home Alone (1990) | TMDB 7.5, IMDb 7.8, Rotten Tomatoes 66% | requested now (approved)" in first
    assert "movie:10719 | Elf (2003) | TMDB 6.7 | not requested: this server's limit is reached" in first
    await scout.request_top(["christmas"], "movie", "best", 10)
    assert "requested now" not in await scout.request_top(["christmas"], "movie", "best", 10)
    assert filed(fake) == [(771, []), (10719, [])]


async def test_a_list_stops_at_the_quota(scout: Scout, fake: FakeSeerr) -> None:
    fake.left[MEMBER] = {"movie": 1, "tv": 5}
    text = await scout.request_top(["christmas"], "movie", "best", 10)
    assert "Elf (2003) | TMDB 6.7 | not requested: Movie Quota exceeded" in text
    assert "Tiny Christmas (2001) | no rating | not requested: the quota is used up" in text
    assert filed(fake) == [(771, [])]


async def test_a_list_is_requested_without_the_scores_of_other_sites(scout: Scout, fake: FakeSeerr) -> None:
    for number in (771, 508965):
        fake.faults[f"/movie/{number}/ratingscombined"] = [500, 500]
    text = await scout.request_top(["christmas"], "movie", "best", 10)
    assert "Home Alone (1990) | TMDB 7.5 | requested now (approved)" in text
    assert filed(fake) == [(771, []), (10719, []), (900, [])]


async def test_a_list_that_cannot_be_read_requests_nothing(scout: Scout, fake: FakeSeerr) -> None:
    with pytest.raises(InputError, match="Not known as a genre"):
        await scout.request_top(["qwertyuiop"], "movie", "best", 10)
    fake.faults["/movie/771"] = [500, 500]
    with pytest.raises(SeerrError, match=r"^Nothing was requested\. Could not read movie:771"):
        await scout.request_top(["christmas"], "movie", "best", 10)
    assert filed(fake) == []


async def test_every_request_leaves_one_line_in_the_log(scout: Scout, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, "seerr_scout")
    await scout.request(["movie:771", "tv:1396"], "1-2")
    assert [record.getMessage() for record in caplog.records] == [
        f"requested movie:771 seasons=- as user {MEMBER}: request 1, approved",
        f"requested tv:1396 seasons=1-2 as user {MEMBER}: request 2, approved",
    ]


async def test_the_list_of_requests(scout: Scout, fake: FakeSeerr) -> None:
    assert await scout.requests() == "Nothing has been requested yet."
    await scout.request(["movie:771", "movie:137", "tv:1396"], "1-2")
    for row in fake.requests:
        row["createdAt"] = LONG_AGO
    fake.requests[0] |= {"status": 5, "media": {"tmdbId": 771, "status": 5}}
    fake.requests[1]["media"]["downloadStatus"] = [{"size": 200, "sizeLeft": 50}, {"size": 200, "sizeLeft": 150}]
    fake.requests.append(fake.requests[0] | {"requestedBy": {"id": GUEST}})
    assert (await scout.requests()).splitlines() == [
        "Latest requests, newest first:",
        "tv:1396 | Breaking Bad (2008) | season 1-2 | approved, not in the library yet | 2026-01-02",
        "movie:137 | Groundhog Day (1993) | downloading, 50 % done | 2026-01-02",
        "movie:771 | Home Alone (1990) | in the library | 2026-01-02",
    ]


async def test_requests_that_went_another_way(scout: Scout, fake: FakeSeerr) -> None:
    await scout.request(["movie:771", "movie:137", "movie:10719"])
    fake.requests[0]["status"] = 3
    fake.requests[1] |= {"status": 5, "media": {"tmdbId": 137, "status": 7}}
    fake.requests[2] |= {"createdAt": "soon", "media": {"tmdbId": 5, "status": 4}}
    lines = (await scout.requests()).splitlines()[1:]
    assert lines[0] == "movie:5 | Unknown title | partly in the library | date unknown"
    assert "removed from the library" in lines[1]
    assert "declined" in lines[2]
