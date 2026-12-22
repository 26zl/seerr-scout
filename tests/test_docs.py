"""The documents say what the code does."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fake_seerr import API_KEY, FakeSeerr
from mcp import Client

from seerr_scout.config import Config, read
from seerr_scout.scout import Scout
from seerr_scout.seerr import Seerr
from seerr_scout.server import build_server

ROOT = Path(__file__).parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
CONTRIBUTING = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")


def rows(heading: str) -> dict[str, str]:
    """The table under a heading: first column without backticks, and the whole row."""
    section = README.split(f"\n## {heading}\n", 1)[1].split("\n## ", 1)[0]
    return {match[1]: match[0] for match in re.finditer(r"^\| `(\w+)`.*$", section, re.MULTILINE)}


def test_every_setting_is_described_with_its_default() -> None:
    config, reader = read({}, http=True)
    described = rows("Settings")
    files = {name for name in reader.names if name.endswith("_FILE")}
    assert set(described) == set(reader.names) - files
    for name in files:
        assert f"`{name}`" in README
    defaults = {
        "SCOUT_REQUESTS": config.requests, "SCOUT_MAX_PER_CALL": config.max_per_call,
        "SCOUT_MAX_PER_DAY": config.max_per_day, "SCOUT_HOST": config.host, "SCOUT_PORT": config.port,
        "SCOUT_LOG_LEVEL": config.log_level,
    }  # fmt: skip
    for name, default in defaults.items():
        assert f"| `{default}` |" in described[name], name


def test_the_example_holds_only_real_settings() -> None:
    _, reader = read({}, http=True)
    named = re.findall(r"^(\w+)=", (ROOT / ".env.example").read_text(encoding="utf-8"), re.MULTILINE)
    assert named
    assert set(named) <= set(reader.names)


@pytest.mark.anyio
async def test_every_tool_is_described(config: Config) -> None:
    seerr = Seerr("http://seerr.test", API_KEY, 2, transport=FakeSeerr().transport())
    async with Client(build_server(Scout(seerr, config), config)) as client:
        tools = {tool.name for tool in (await client.list_tools()).tools}
    await seerr.close()
    assert set(rows("Tools")) == tools


def test_every_install_command_names_the_same_source() -> None:
    sources = re.findall(r"git\+https://[\w./-]+", README)
    assert len(sources) >= 5
    assert set(sources) == {"git+https://github.com/26zl/seerr-scout"}


def test_the_measured_cases_are_whole() -> None:
    clues, described = (
        json.loads((ROOT / "evals" / name).read_text(encoding="utf-8")) for name in ("clues.json", "described.json")
    )
    for name, cases in {**clues, "described": described}.items():
        for case in cases:
            assert re.fullmatch(r"(movie|tv):\d+", case["id"]), (name, case["title"])
            assert case.get("clues") or case.get("asked")
        assert f"of {len(cases)} |" in CONTRIBUTING, name
