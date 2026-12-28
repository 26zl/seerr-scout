"""The HTTP server: who gets in, and what the health check tells."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any

import anyio
import httpx2
import pytest
from fake_seerr import FakeSeerr
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from seerr_scout.config import Config
from seerr_scout.scout import Scout
from seerr_scout.seerr import Seerr
from seerr_scout.server import RequireToken, build_app, build_server

pytestmark = pytest.mark.anyio

TOKEN = "correct-token-of-32-characters-00"
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"},
    },
}
HEADERS = {
    "authorization": f"Bearer {TOKEN}",
    "accept": "application/json, text/event-stream",
    "content-type": "application/json",
}


@asynccontextmanager
async def running(app: ASGIApp) -> AsyncIterator[httpx2.AsyncClient]:
    """The app with its lifespan, reached without a port."""
    started, stop = anyio.Event(), anyio.Event()

    async def receive() -> Message:
        if not started.is_set():
            return {"type": "lifespan.startup"}
        await stop.wait()
        return {"type": "lifespan.shutdown"}

    async def send(message: Message) -> None:
        if message["type"] == "lifespan.startup.complete":
            started.set()

    async def live() -> None:
        await app({"type": "lifespan", "asgi": {"version": "3.0"}}, receive, send)

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(live)
        await started.wait()
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://127.0.0.1:5056"
        ) as client:
            yield client
        stop.set()


@pytest.fixture
def app(seerr: Seerr, config: Config) -> ASGIApp:
    config = replace(config, token=TOKEN)
    return build_app(build_server(Scout(seerr, config), config), seerr, config)


async def post(client: httpx2.AsyncClient, body: dict[str, Any], **headers: str) -> httpx2.Response:
    return await client.post("/mcp", json=body, headers=HEADERS | {k.replace("_", "-"): v for k, v in headers.items()})


async def test_a_client_with_the_token_is_served(app: ASGIApp) -> None:
    async with running(app) as client:
        answer = await post(client, INITIALIZE)
        assert answer.status_code == 200
        assert answer.json()["result"]["serverInfo"]["name"] == "seerr-scout"
        listed = await post(
            client, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, mcp_protocol_version="2025-06-18"
        )
        assert len(listed.json()["result"]["tools"]) == 7


@pytest.mark.parametrize(
    "authorization",
    ["", "Bearer", "Bearer wrong", f"Basic {TOKEN}", f"Bearer {TOKEN}x", f"Bearer {TOKEN[:-1]}", TOKEN],
)
async def test_everyone_else_is_refused(app: ASGIApp, fake: FakeSeerr, authorization: str) -> None:
    async with running(app) as client:
        for path in ("/mcp", "/", "/healthz/", "/healthz/../mcp"):
            answer = await client.post(path, content="{}", headers=HEADERS | {"authorization": authorization})
            assert (answer.status_code, answer.text) == (401, "Unauthorized")
    assert fake.calls == []


async def test_a_second_authorization_header_is_refused(app: ASGIApp) -> None:
    headers = [*HEADERS.items(), ("authorization", "Bearer wrong")]
    async with running(app) as client:
        assert (await client.post("/mcp", json=INITIALIZE, headers=headers)).status_code == 401


async def test_other_connections_than_http_are_ignored() -> None:
    async def inner(scope: Scope, receive: Receive, send: Send) -> None:
        raise AssertionError("must not be reached")

    async def nothing(*_: Any) -> Any:
        raise AssertionError("must not be used")

    await RequireToken(inner, TOKEN)({"type": "websocket", "path": "/healthz", "headers": []}, nothing, nothing)


async def test_a_server_without_a_token_cannot_be_built(seerr: Seerr, config: Config) -> None:
    with pytest.raises(ValueError, match="needs a token"):
        build_app(build_server(Scout(seerr, config), config), seerr, config)


async def test_a_web_page_cannot_call_the_server(app: ASGIApp) -> None:
    async with running(app) as client:
        assert (await post(client, INITIALIZE, origin="https://evil.example")).status_code == 403
        asked = await client.options("/mcp", headers={"origin": "https://evil.example"})
        assert (asked.status_code, "access-control-allow-origin" in asked.headers) == (401, False)


async def test_named_hosts_and_origins(seerr: Seerr, config: Config) -> None:
    config = replace(config, token=TOKEN, allowed_hosts=("scout.example",), allowed_origins=("https://chat.example",))
    app = build_app(build_server(Scout(seerr, config), config), seerr, config)
    async with running(app) as client:
        assert (await post(client, INITIALIZE)).status_code == 421
        assert (await post(client, INITIALIZE, host="scout.example.evil.example")).status_code == 421
        for host in ("scout.example", "scout.example:5056", "Scout.Example:443"):
            assert (await post(client, INITIALIZE, host=host)).status_code == 200
        assert (await post(client, INITIALIZE, host="scout.example", origin="https://chat.example")).status_code == 200


async def test_a_large_body_is_refused(app: ASGIApp) -> None:
    async with running(app) as client:
        body = json.dumps(INITIALIZE | {"padding": "x" * 70_000})
        assert (await client.post("/mcp", content=body, headers=HEADERS)).status_code == 413


async def test_the_health_check_needs_no_token_and_asks_seldom(app: ASGIApp, fake: FakeSeerr) -> None:
    async with running(app) as client:
        for _ in range(3):
            answer = await client.get("/healthz")
            assert (answer.status_code, answer.json()) == (200, {"status": "ok", "seerr": "ok"})
    assert fake.paths() == ["/auth/me"]


@pytest.mark.parametrize(("faults", "state"), [([403], "refused"), ([httpx2.ConnectError("no")] * 2, "unreachable")])
async def test_the_health_check_tells_why_seerr_is_not_there(
    app: ASGIApp, fake: FakeSeerr, faults: list[int | Exception | None], state: str
) -> None:
    fake.faults["/auth/me"] = faults
    async with running(app) as client:
        assert (await client.get("/healthz")).json() == {"status": "ok", "seerr": state}
