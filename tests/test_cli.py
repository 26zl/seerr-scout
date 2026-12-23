"""The program as a user starts it."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator, Mapping
from pathlib import Path

import httpx2
import pytest
from fake_seerr import API_KEY, MEMBER, FakeSeerr, served
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

from seerr_scout import __version__

TOKEN = "correct-token-of-32-characters-00"
PROGRAM = [sys.executable, "-m", "seerr_scout"]


@pytest.fixture
def env(fake: FakeSeerr) -> Iterator[dict[str, str]]:
    with served(fake) as url:
        yield {"SEERR_URL": url, "SEERR_API_KEY": API_KEY, "SEERR_USER_ID": str(MEMBER)}


def run(*arguments: str, env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        [*PROGRAM, *arguments], env=_clean() | dict(env or {}), capture_output=True, text=True, timeout=30, check=False
    )


def _clean() -> dict[str, str]:
    return {name: value for name, value in os.environ.items() if not name.startswith(("SEERR_", "SCOUT_"))}


def test_version_and_help() -> None:
    assert run("--version").stdout == f"seerr-scout {__version__}\n"
    assert "--check" in run("--help").stdout


def test_wrong_settings_are_listed() -> None:
    result = run("--check")
    assert result.returncode == 2
    assert result.stdout == ""
    for name in ("SEERR_URL", "SEERR_API_KEY", "SEERR_USER_ID"):
        assert name in result.stderr
    assert "Traceback" not in result.stderr


def test_the_check_tells_who_the_server_acts_as(env: dict[str, str]) -> None:
    result = run("--check", env=env)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "Seerr 3.5.2 answers; requests are made as user 2, mode ask",
        "films: approved at once, at most 10 per 7 days",
        "series: approved at once, at most 10 per 7 days (counted in seasons)",
    ]


def test_the_check_warns_about_an_administrator(env: dict[str, str], fake: FakeSeerr) -> None:
    result = run("--check", env=env | {"SEERR_USER_ID": "1"})
    assert "Warning: this user manages requests" in result.stdout
    assert "no quota" in result.stdout
    fake.permissions[1] = 262144
    result = run("--check", env=env | {"SEERR_USER_ID": "1"})
    assert result.stdout.splitlines()[1:] == [
        "films: need approval, no quota",
        "series: this user may not request them",
    ]


def test_the_check_fails_when_seerr_refuses(env: dict[str, str]) -> None:
    result = run("--check", env=env | {"SEERR_USER_ID": "99"})
    assert (result.returncode, result.stdout) == (1, "")
    assert "refused the API key, or its user id does not exist" in result.stderr


@pytest.mark.anyio
async def test_stdio(env: dict[str, str], fake: FakeSeerr) -> None:
    command = StdioServerParameters(
        command=PROGRAM[0], args=PROGRAM[1:], env=_clean() | env | {"SCOUT_REQUESTS": "auto"}
    )
    async with Client(command) as client:
        assert len((await client.list_tools()).tools) == 7
        result = await client.call_tool("request_titles", {"ids": ["movie:771"]})
    assert not result.is_error
    assert [row["media"]["tmdbId"] for row in fake.requests] == [771]


@pytest.mark.anyio
async def test_the_log_holds_what_was_requested_and_not_what_was_asked(env: dict[str, str], tmp_path: Path) -> None:
    settings = {"SCOUT_REQUESTS": "auto", "SCOUT_LOG_LEVEL": "DEBUG"}
    command = StdioServerParameters(command=PROGRAM[0], args=PROGRAM[1:], env=_clean() | env | settings)
    with (tmp_path / "log").open("w+", encoding="utf-8") as errors:
        async with Client(stdio_client(command, errlog=errors)) as client:
            await client.call_tool("request_titles", {"ids": ["movie:771"]})
            await client.call_tool("search_titles", {"names": ["a private wish"]})
            await client.call_tool("top_titles", {"about": ["private wish"], "message": "A private wish"})
            await client.call_tool("title_details", {"id": "a private wish"})
        errors.seek(0)
        log = errors.read()
    assert "requested movie:771" in log
    assert "title_details: InputError" in log
    assert "private" not in log
    assert "httpcore2" not in log


def test_http_from_start_to_stop(env: dict[str, str]) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = str(probe.getsockname()[1])
    settings = {"SCOUT_PORT": port, "SCOUT_TOKEN": TOKEN}
    server = subprocess.Popen(  # noqa: S603
        [*PROGRAM, "--http"], env=_clean() | env | settings, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    try:
        deadline = time.monotonic() + 20
        while run("--healthcheck", env=settings).returncode:
            assert time.monotonic() < deadline, "the server did not start"
            assert server.poll() is None
        address = f"http://127.0.0.1:{port}"
        assert httpx2.get(f"{address}/healthz").json() == {"status": "ok", "seerr": "ok"}
        refused = httpx2.post(f"{address}/mcp", json={})
        assert refused.status_code == 401
        assert "server" not in refused.headers
    finally:
        server.terminate()
        output, log = server.communicate(timeout=20)
    assert server.returncode in (0, -15)
    assert output == ""
    assert "requests are made as user 2" in log
    assert TOKEN not in log
    assert API_KEY not in log


def test_the_health_check_fails_when_nothing_answers() -> None:
    assert run("--healthcheck", env={"SCOUT_PORT": "1"}).returncode == 1
    assert run("--healthcheck", env={"SCOUT_PORT": "none"}).returncode == 1


def test_http_starts_before_seerr_does() -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = str(probe.getsockname()[1])
    settings = {
        "SEERR_URL": "http://127.0.0.1:1", "SEERR_API_KEY": API_KEY, "SEERR_USER_ID": "2",
        "SCOUT_PORT": port, "SCOUT_TOKEN": TOKEN,
    }  # fmt: skip
    server = subprocess.Popen(  # noqa: S603
        [*PROGRAM, "--http"], env=_clean() | settings, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True
    )
    try:
        deadline = time.monotonic() + 20
        while run("--healthcheck", env=settings).returncode:
            assert time.monotonic() < deadline, "the server did not start"
        assert httpx2.get(f"http://127.0.0.1:{port}/healthz").json()["seerr"] == "unreachable"
    finally:
        server.terminate()
        _, log = server.communicate(timeout=20)
    assert "Seerr does not answer" in log
