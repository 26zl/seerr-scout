from __future__ import annotations

import logging

import httpx2
import pytest
from fake_seerr import API_KEY, MEMBER, FakeSeerr

from seerr_scout.seerr import LostError, RefusedError, Seerr, SeerrError

pytestmark = pytest.mark.anyio

FILM = {"mediaType": "movie", "mediaId": 771}


async def test_calls_are_made_as_the_chosen_user(seerr: Seerr) -> None:
    assert (await seerr.get("/auth/me"))["id"] == MEMBER


async def test_reserved_characters_are_encoded(seerr: Seerr, fake: FakeSeerr) -> None:
    await seerr.get(
        "/discover/movies", keywords="1|2", genre="35,10751", sortBy="vote_count.desc", page=1, language="all"
    )
    assert fake.paths() == [
        "/discover/movies?keywords=1%7C2&genre=35%2C10751&sortBy=vote_count.desc&page=1&language=all"
    ]


@pytest.mark.parametrize("fault", [502, httpx2.ConnectError("refused"), httpx2.ReadError("reset")])
async def test_a_read_is_tried_twice(seerr: Seerr, fake: FakeSeerr, fault: int | Exception) -> None:
    fake.faults["/status"] = [fault]
    assert (await seerr.get("/status"))["version"] == "3.5.2"
    assert len(fake.calls) == 2


async def test_a_read_that_fails_twice_is_an_error(seerr: Seerr, fake: FakeSeerr) -> None:
    fake.faults["/status"] = [httpx2.ConnectError("no"), httpx2.ConnectError("no")]
    with pytest.raises(SeerrError, match=r"^Seerr does not answer$"):
        await seerr.get("/status")
    fake.faults["/status"] = [500, 500]
    with pytest.raises(SeerrError, match=r"an error \(500\)"):
        await seerr.get("/status")


async def test_a_wait_that_ran_out_is_not_repeated(seerr: Seerr, fake: FakeSeerr) -> None:
    fake.faults["/status"] = [httpx2.ReadTimeout("slow")]
    with pytest.raises(SeerrError, match=r"^Seerr does not answer$"):
        await seerr.get("/status")
    assert len(fake.calls) == 1


@pytest.mark.parametrize(("fault", "error"), [(502, SeerrError), (httpx2.ReadTimeout("slow"), LostError)])
async def test_a_request_is_never_sent_twice(
    seerr: Seerr, fake: FakeSeerr, fault: int | Exception, error: type[SeerrError]
) -> None:
    fake.faults["POST /request"] = [fault]
    with pytest.raises(SeerrError) as caught:
        await seerr.create_request(FILM)
    assert type(caught.value) is error
    assert fake.paths("POST") == ["/request"]


async def test_the_answers_to_a_request(seerr: Seerr, fake: FakeSeerr) -> None:
    filed = await seerr.create_request(FILM)
    assert filed is not None
    assert filed["status"] == 2
    with pytest.raises(RefusedError, match="already exists"):
        await seerr.create_request(FILM)
    fake.faults["POST /request"] = [202]
    assert await seerr.create_request(FILM) is None


async def test_a_wrong_key_or_user_is_explained(fake: FakeSeerr) -> None:
    for key, user in (("wrong", MEMBER), (API_KEY, 99)):
        client = Seerr("http://seerr.test", key, user, transport=fake.transport())
        with pytest.raises(SeerrError, match="refused the API key, or its user id does not exist"):
            await client.get("/auth/me")
        await client.close()


@pytest.mark.parametrize(
    ("answer", "text"),
    [
        (httpx2.Response(302, headers={"location": "https://login.test"}), "redirect"),
        (httpx2.Response(200, text="<html>hello</html>"), "does not answer like Seerr"),
        (httpx2.Response(200, text="null"), "does not answer like Seerr"),
        (httpx2.Response(200, json=["a list"]), "does not answer like Seerr"),
    ],
)
async def test_something_else_at_the_address_is_explained(answer: httpx2.Response, text: str) -> None:
    client = Seerr("http://seerr.test", API_KEY, 1, transport=httpx2.MockTransport(lambda _: answer))
    with pytest.raises(SeerrError, match=text):
        await client.get("/status")
    await client.close()


async def test_only_keyword_and_company_searches_are_kept(seerr: Seerr, fake: FakeSeerr) -> None:
    for _ in range(2):
        await seerr.get("/search/keyword", query="christmas", page=1)
        await seerr.get("/movie/771")
    assert fake.paths() == ["/search/keyword?query=christmas&page=1", "/movie/771", "/movie/771"]


async def test_the_key_never_reaches_the_log(seerr: Seerr, fake: FakeSeerr, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    fake.faults["/status"] = [httpx2.ConnectError("no"), httpx2.ConnectError("no")]
    with pytest.raises(SeerrError):
        await seerr.get("/status")
    assert caplog.records
    assert API_KEY not in caplog.text
