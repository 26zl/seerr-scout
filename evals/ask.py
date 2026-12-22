"""Measures how often a local model's first tool call finds the title someone describes. Requests nothing.

Usage: python evals/ask.py MODEL, with Ollama at OLLAMA_URL and the Seerr of the environment.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import statistics
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx2
from mcp import Client

from seerr_scout.config import ConfigError, load
from seerr_scout.scout import Scout
from seerr_scout.seerr import Seerr
from seerr_scout.server import INSTRUCTIONS, build_server

OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")


async def ask(ollama: httpx2.AsyncClient, model: str, question: str, tools: list[dict[str, Any]]) -> dict[str, Any]:
    """The first tool call the model makes, with the wording and the tools a client would give it."""
    messages = [{"role": "system", "content": INSTRUCTIONS}, {"role": "user", "content": question}]
    answer = await ollama.post(
        "/api/chat", json={"model": model, "messages": messages, "tools": tools, "stream": False}
    )
    calls = answer.raise_for_status().json()["message"].get("tool_calls") or []
    return calls[0]["function"] if calls else {"name": "no tool", "arguments": {}}


async def main() -> int:
    try:
        config = replace(load(os.environ, http=False), requests="ask")
        model = sys.argv[1]
    except (ConfigError, IndexError) as error:
        print(error if isinstance(error, ConfigError) else __doc__, file=sys.stderr)
        return 2
    cases = json.loads((Path(__file__).parent / "described.json").read_text(encoding="utf-8"))
    seerr = Seerr(config.seerr_url, config.seerr_api_key, config.seerr_user_id)
    places, seconds = [], []
    async with (
        Client(build_server(Scout(seerr, config), config)) as client,
        httpx2.AsyncClient(base_url=OLLAMA, timeout=600) as ollama,
    ):
        tools = [
            {
                "type": "function",
                "function": {"name": t.name, "description": t.description, "parameters": t.input_schema},
            }
            for t in (await client.list_tools()).tools
        ]
        for case in cases:
            started = time.monotonic()
            call = await ask(ollama, model, case["asked"], tools)
            seconds.append(time.monotonic() - started)
            text = ""
            if call["name"] in ("search_titles", "identify_title"):
                result = await client.call_tool(call["name"], call["arguments"])
                text = "\n".join(getattr(part, "text", "") for part in result.content)
            found = re.findall(r"^((?:movie|tv):\d+) \|", text, re.MULTILINE)
            places.append(found.index(case["id"]) + 1 if case["id"] in found else 0)
            if places[-1] != 1:
                where = f"number {places[-1]}" if places[-1] else "not found"
                print(f"  {case['title']}: {where}, {call['name']} {call['arguments']}", flush=True)
    await seerr.close()
    first, listed = places.count(1), sum(place > 0 for place in places)
    print(f"{model}: first {first}, in the list {listed} of {len(cases)}; {statistics.median(seconds):.0f} s for one")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
