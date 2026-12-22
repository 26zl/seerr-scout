"""Measures how often identify_title finds a known title. Reads from the Seerr in the environment, requests nothing."""

from __future__ import annotations

import asyncio
import json
import os
import statistics
import sys
import time
from pathlib import Path
from typing import Any

from seerr_scout.config import ConfigError, load
from seerr_scout.identify import identify
from seerr_scout.seerr import Seerr
from seerr_scout.terms import Terms

AT_ONCE = 3


async def main() -> int:
    try:
        config = load(os.environ, http=False)
    except ConfigError as error:
        print(error, file=sys.stderr)
        return 2
    seerr = Seerr(config.seerr_url, config.seerr_api_key, config.seerr_user_id)
    terms, gate = Terms(seerr), asyncio.Semaphore(AT_ONCE)
    sets: dict[str, list[dict[str, Any]]] = json.loads((Path(__file__).parent / "clues.json").read_text())

    async def place(case: dict[str, Any]) -> tuple[int, float]:
        async with gate:
            started = time.monotonic()
            found = await identify(seerr, terms, case["clues"], case.get("guesses", ()))
        refs = [match.title.ref for match in found.matches]
        return (refs.index(case["id"]) + 1 if case["id"] in refs else 0), time.monotonic() - started

    for name, cases in sets.items():
        results = await asyncio.gather(*(place(case) for case in cases))
        places = [found for found, _ in results]
        for case, found in zip(cases, places, strict=True):
            if found != 1:
                where = f"number {found}" if found else "not found"
                print(f"  {case['title']}: {where}, from {case['clues']} {case.get('guesses', '')}")
        first, five = places.count(1), sum(found > 0 for found in places)
        seconds = statistics.median(seconds for _, seconds in results)
        print(
            f"{name}: first {first}, in the list {five} of {len(cases)}; {seconds:.1f} s for one, {AT_ONCE} at a time"
        )
    await seerr.close()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
