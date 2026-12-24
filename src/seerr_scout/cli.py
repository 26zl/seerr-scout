"""The command line: serve over stdio or HTTP, or check the settings."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import urllib.error
import urllib.request
from collections.abc import Sequence

from . import HEALTH_PATH, __version__
from .config import ConfigError, load


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="seerr-scout", description="An MCP server for Seerr. Speaks stdio by default."
    )
    parser.add_argument("--http", action="store_true", help="serve streamable HTTP at /mcp instead of stdio")
    parser.add_argument("--check", action="store_true", help="check the settings against Seerr and exit")
    parser.add_argument("--healthcheck", action="store_true", help="ask a running HTTP server for its health and exit")
    parser.add_argument("--version", action="version", version=f"seerr-scout {__version__}")
    options = parser.parse_args(argv)

    if options.healthcheck:
        return _healthcheck(os.environ.get("SCOUT_PORT", "") or "5056")
    try:
        config = load(os.environ, http=options.http)
    except ConfigError as error:
        print(f"seerr-scout: the settings are not usable:\n{error}", file=sys.stderr)
        return 2
    # Standard output belongs to the protocol in stdio mode.
    logging.basicConfig(level=config.log_level, stream=sys.stderr, format="%(asctime)s %(levelname)s %(message)s")
    # At INFO httpx2 and mcp log addresses and what was asked for, and httpcore2 does so at DEBUG.
    for library in ("httpx2", "httpcore2", "mcp"):
        logging.getLogger(library).setLevel(logging.WARNING)

    # Imported here because it takes most of a second, and a container asks for its health all day.
    from . import run

    if options.check:
        return asyncio.run(run.check(config))
    asyncio.run(run.serve_http(config) if options.http else run.serve_stdio(config))
    return 0


def _healthcheck(port: str) -> int:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{int(port)}{HEALTH_PATH}", timeout=5) as answer:
            return 0 if answer.status == 200 else 1
    except (OSError, ValueError, urllib.error.URLError):
        return 1
