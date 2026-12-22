"""Runs the server, or checks its settings against Seerr."""

from __future__ import annotations

import logging
import sys

import uvicorn

from .config import Config
from .scout import Scout
from .seerr import Seerr, SeerrError
from .server import build_app, build_server

log = logging.getLogger(__name__)

ADMIN, MANAGE_REQUESTS = 2, 16
MAY_REQUEST = {"films": 32 | 262144, "series": 32 | 524288}
AUTO_APPROVED = {"films": 128 | 256, "series": 128 | 512}


async def serve_stdio(config: Config) -> None:
    seerr = Seerr(config.seerr_url, config.seerr_api_key, config.seerr_user_id)
    try:
        await build_server(Scout(seerr, config), config).run_stdio_async()
    finally:
        await seerr.close()


async def serve_http(config: Config) -> None:
    seerr = Seerr(config.seerr_url, config.seerr_api_key, config.seerr_user_id)
    try:
        for line in await describe(seerr, config):
            log.info(line)
    except SeerrError as error:
        # Seerr may start after this server; every tool call tries again.
        log.warning("%s", error)
    app = build_app(build_server(Scout(seerr, config), config), seerr, config)
    settings = uvicorn.Config(
        app,
        host=config.host,
        port=config.port,
        log_config=None,
        access_log=False,
        proxy_headers=False,
        server_header=False,
        timeout_graceful_shutdown=10,
    )
    try:
        await uvicorn.Server(settings).serve()
    finally:
        await seerr.close()


async def check(config: Config) -> int:
    seerr = Seerr(config.seerr_url, config.seerr_api_key, config.seerr_user_id)
    try:
        for line in await describe(seerr, config):
            print(line)
    except SeerrError as error:
        print(f"seerr-scout: {error}", file=sys.stderr)
        return 1
    finally:
        await seerr.close()
    return 0


async def describe(seerr: Seerr, config: Config) -> list[str]:
    """Who the server acts as in Seerr and what that user may do."""
    status = await seerr.get("/status")
    user = await seerr.get("/auth/me")
    quota = await seerr.get(f"/user/{seerr.user_id}/quota")
    allowed = int(user.get("permissions") or 0)
    lines = [
        f"Seerr {status.get('version')} answers; requests are made as user {user.get('id')}, mode {config.requests}"
    ]
    if allowed & (ADMIN | MANAGE_REQUESTS):
        lines.append("Warning: this user manages requests, so Seerr approves its own at once and applies no quota")
    for noun, kind in (("films", "movie"), ("series", "tv")):
        if not allowed & (ADMIN | MAY_REQUEST[noun]):
            lines.append(f"{noun}: this user may not request them")
            continue
        approval = "approved at once" if allowed & (ADMIN | MANAGE_REQUESTS | AUTO_APPROVED[noun]) else "need approval"
        limit = quota.get(kind) or {}
        most = f"at most {limit['limit']} per {limit.get('days')} days" if limit.get("limit") else "no quota"
        lines.append(
            f"{noun}: {approval}, {most}{' (counted in seasons)' if kind == 'tv' and limit.get('limit') else ''}"
        )
    return lines
