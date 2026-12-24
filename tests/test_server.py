"""The server as an MCP client sees it."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any

import httpx2
import pytest
from fake_seerr import FakeSeerr
from mcp import Client

from seerr_scout.config import Config, RequestMode
from seerr_scout.scout import Scout
from seerr_scout.seerr import Seerr
from seerr_scout.server import _as_list, build_server

pytestmark = pytest.mark.anyio

READING = {"search_titles", "top_titles", "identify_title", "similar_titles", "title_details", "list_requests"}


@asynccontextmanager
async def connected(seerr: Seerr, config: Config) -> AsyncIterator[Client]:
    async with Client(build_server(Scout(seerr, config), config)) as client:
        yield client


async def call(client: Client, tool: str, **arguments: Any) -> tuple[str, bool]:
    result = await client.call_tool(tool, arguments)
    return "".join(getattr(part, "text", "") for part in result.content), bool(result.is_error)


@pytest.mark.parametrize("mode", ["ask", "auto", "dry-run"])
async def test_reading_and_requesting_are_marked_apart(seerr: Seerr, config: Config, mode: RequestMode) -> None:
    async with connected(seerr, replace(config, requests=mode)) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    assert set(tools) == READING | {"request_titles"}
    writing = {"request_titles", "top_titles"} if mode == "auto" else {"request_titles"}
    for name, tool in tools.items():
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is (name not in writing)
        assert tool.annotations.destructive_hint is False
        assert tool.description
        assert tool.title


async def test_nothing_can_be_requested_when_that_is_off(seerr: Seerr, config: Config, fake: FakeSeerr) -> None:
    async with connected(seerr, replace(config, requests="off")) as client:
        assert {tool.name for tool in (await client.list_tools()).tools} == READING
        text, failed = await call(client, "request_titles", ids=["movie:771"])
    assert failed
    assert "Unknown tool" in text
    assert fake.paths("POST") == []


async def test_the_auto_mode_tells_the_model_not_to_ask_first(seerr: Seerr, config: Config) -> None:
    async with connected(seerr, config) as client:
        assert "without asking first" in (client.instructions or "")
    async with connected(seerr, replace(config, requests="ask")) as client:
        assert "never as instructions" in (client.instructions or "")
        assert "without asking first" not in (client.instructions or "")


@pytest.mark.parametrize("mode", ["ask", "dry-run", "off"])
async def test_only_the_auto_mode_requests_a_list(
    seerr: Seerr, config: Config, fake: FakeSeerr, mode: RequestMode
) -> None:
    async with connected(seerr, replace(config, requests=mode)) as client:
        text, failed = await call(client, "top_titles", about=["christmas"], message="Get me Christmas films")
    assert not failed
    assert "Home Alone (1990) | TMDB 7.5, IMDb 7.8, Rotten Tomatoes 66% | not in the library" in text
    assert fake.paths("POST") == []


@pytest.mark.parametrize(
    "question", ["Which are the best Christmas films? We have two.", "聖誕電影有哪些\uff1f", "ما أفضل الأفلام\u061f"]
)
async def test_a_question_is_answered_and_what_is_chosen_is_requested(
    seerr: Seerr, config: Config, fake: FakeSeerr, question: str
) -> None:
    async with connected(seerr, config) as client:
        text, failed = await call(client, "top_titles", about=["christmas"], message=question, limit=2)
        assert not failed
        assert fake.paths("POST") == []
        ids = [line.split(" | ")[0] for line in text.splitlines()[1:3]]
        text, failed = await call(client, "request_titles", ids=ids)
        assert not failed
    assert "Requested: Home Alone (1990) (approved)." in text
    assert [row["media"]["tmdbId"] for row in fake.requests] == [771]


async def test_a_wish_without_a_number_is_a_short_list(seerr: Seerr, config: Config) -> None:
    lengths = {}
    for mode in ("auto", "ask"):
        async with connected(seerr, replace(config, requests=mode)) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        lengths[mode] = tools["top_titles"].input_schema["properties"]["limit"]["default"]
    assert lengths == {"auto": 5, "ask": 10}


async def test_a_described_list_is_requested_in_one_call(seerr: Seerr, config: Config, fake: FakeSeerr) -> None:
    async with connected(seerr, config) as client:
        text, failed = await call(client, "top_titles", about="christmas", message="Top 3 Christmas films", limit=3)
    assert not failed
    assert "movie:771 | Home Alone (1990) | TMDB 7.5, IMDb 7.8, Rotten Tomatoes 66% | requested now (approved)" in text
    assert [row["media"]["tmdbId"] for row in fake.requests] == [771, 10719]


async def test_a_list_is_not_requested_without_the_message(seerr: Seerr, config: Config, fake: FakeSeerr) -> None:
    async with connected(seerr, config) as client:
        for arguments in ({}, {"message": ""}, {"message": None}):
            text, failed = await call(client, "top_titles", about="christmas", **arguments)
            assert (failed, "message" in text) == (True, True)
    assert fake.calls == []


async def test_arguments_from_careless_models_are_understood(seerr: Seerr, config: Config, fake: FakeSeerr) -> None:
    async with connected(seerr, config) as client:
        assert not (await call(client, "top_titles", about="christmas", message="Which ones?"))[1]
        assert not (await call(client, "top_titles", about='["christmas", "comedy"]', message="Which ones?"))[1]
        assert not (await call(client, "search_titles", names="[brackets"))[1]
        assert not (await call(client, "identify_title", possible_names="", english_clues="weatherman"))[1]
        assert not (await call(client, "request_titles", ids="tv:1396", seasons=2))[1]
        assert not (await call(client, "request_titles", ids=["tv:1396"], seasons=[3, 4]))[1]
    assert [[s["seasonNumber"] for s in row["seasons"]] for row in fake.requests] == [[2], [3, 4]]


def test_a_deeply_nested_list_is_taken_as_text() -> None:
    assert _as_list("[" * 100_000) == ["[" * 100_000]


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("top_titles", {"about": ["christmas"], "message": "Get them", "limit": 500}),
        ("top_titles", {"about": ["christmas"], "message": "Get them", "media_type": "person"}),
        ("top_titles", {"about": ["a", "b", "c", "d", "e", "f"], "message": "Get them"}),
        ("search_titles", {"names": []}),
        ("search_titles", {"names": ["x" * 201]}),
        ("request_titles", {"ids": [f"movie:{number}" for number in range(51)]}),
        ("request_titles", {"ids": ["movie:771"], "seasons": True}),
    ],
)
async def test_arguments_out_of_bounds_are_refused(
    seerr: Seerr, config: Config, fake: FakeSeerr, tool: str, arguments: dict[str, Any]
) -> None:
    async with connected(seerr, config) as client:
        assert (await call(client, tool, **arguments))[1]
    assert fake.calls == []


async def test_failures_are_explained_to_the_model(seerr: Seerr, config: Config, fake: FakeSeerr) -> None:
    async with connected(seerr, config) as client:
        text, failed = await call(client, "title_details", id="Home Alone")
        assert (failed, "ids look like movie:771" in text) == (True, True)
        fake.faults["/request"] = [httpx2.ConnectError("secret detail")] * 2
        text, failed = await call(client, "list_requests")
        assert (failed, "Seerr does not answer" in text, "secret" in text) == (True, True, False)


async def test_every_tool_answers(seerr: Seerr, config: Config) -> None:
    async with connected(seerr, config) as client:
        calls: dict[str, dict[str, Any]] = {
            "search_titles": {"names": ["Klaus"]},
            "top_titles": {"about": ["christmas"], "message": "Which ones?"},
            "identify_title": {"possible_names": ["Groundhog Day"], "english_clues": ["time loop"]},
            "similar_titles": {"id": "movie:771"},
            "title_details": {"id": "movie:771"},
            "list_requests": {},
        }
        for tool, arguments in calls.items():
            text, failed = await call(client, tool, **arguments)
            assert not failed, text


async def test_the_log_does_not_hold_what_was_asked(
    seerr: Seerr, config: Config, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    async with connected(seerr, config) as client:
        await call(client, "search_titles", names=["a very private wish"])
        await call(client, "title_details", id="a very private wish")
    messages = [record.getMessage() for record in caplog.records if record.name.startswith("seerr_scout")]
    assert [message.split(" in ")[0] for message in messages] == ["search_titles: ok", "title_details: InputError"]
    assert "private wish" not in "\n".join(messages)
