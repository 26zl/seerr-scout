"""A client for the part of Seerr's API that this server uses."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

import httpx2

from . import __version__

log = logging.getLogger(__name__)

# Seerr passes most reads on to TMDB, so a burst here is a burst there.
MAX_PARALLEL = 8
RETRY_DELAY = 0.3
# Keyword and company searches hold no library status, so they may be kept.
CACHED_PATHS = ("/search/keyword", "/search/company")
CACHE_SECONDS = 3600
CACHE_ENTRIES = 1000


class SeerrError(Exception):
    """A failure whose text may be shown to the model and the person."""


class RefusedError(SeerrError):
    """Seerr understood a request and said no: quota, permission, duplicate or blocklist."""


class LostError(SeerrError):
    """No answer to a request, which Seerr may have filed all the same."""


class Seerr:
    def __init__(
        self,
        url: str,
        api_key: str,
        user_id: int,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self.user_id = user_id
        self._slots = asyncio.Semaphore(MAX_PARALLEL)
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._http = httpx2.AsyncClient(
            base_url=f"{url}/api/v1",
            headers={
                "Accept": "application/json",
                "User-Agent": f"seerr-scout/{__version__}",
                "X-Api-Key": api_key,
                # Without this header Seerr runs the call as its first user, the administrator.
                "X-API-User": str(user_id),
            },
            timeout=httpx2.Timeout(20, connect=5),
            transport=transport,
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def get(self, path: str, **query: str | int | None) -> dict[str, Any]:
        """Read a path, from the answers kept in memory if it is one of those."""
        url = path + _query_string(query)
        kept = self._cache.get(url)
        if kept and kept[0] > time.monotonic():
            return kept[1]
        try:
            data = _json(await self._read(url))
        except httpx2.TransportError:
            raise SeerrError("Seerr does not answer") from None
        if path in CACHED_PATHS:
            if len(self._cache) >= CACHE_ENTRIES:
                self._cache.clear()
            self._cache[url] = (time.monotonic() + CACHE_SECONDS, data)
        return data

    async def create_request(self, body: Mapping[str, Any]) -> dict[str, Any] | None:
        """File one request, or return None when Seerr had nothing left to request.

        Never sent twice: after a lost connection the first one may have been filed.
        """
        try:
            response = await self._send("POST", "/request", json=body)
        except httpx2.TransportError:
            raise LostError("Seerr stopped answering; look there") from None
        if response.status_code == 202:
            return None
        if response.status_code in (403, 409):
            raise RefusedError(_message(response) or "Seerr refused the request")
        return _json(response)

    async def _read(self, url: str) -> httpx2.Response:
        """A server error or a lost connection is tried once more; a wait that ran out was long enough."""
        try:
            response = await self._send("GET", url)
            if response.status_code < 500:
                return response
        except httpx2.TimeoutException:
            raise
        except httpx2.TransportError:
            pass
        await asyncio.sleep(RETRY_DELAY)
        return await self._send("GET", url)

    async def _send(self, method: str, url: str, **options: Any) -> httpx2.Response:
        async with self._slots:
            try:
                return await self._http.request(method, url, **options)
            except httpx2.TransportError as error:
                log.warning("Seerr did not answer: %s", type(error).__name__)
                raise


def _query_string(query: Mapping[str, str | int | None]) -> str:
    # Seerr answers 400 to a comma, slash or colon that is not percent-encoded.
    pairs = [f"{name}={quote(str(value), safe='')}" for name, value in query.items() if value is not None]
    return "?" + "&".join(pairs) if pairs else ""


def _json(response: httpx2.Response) -> dict[str, Any]:
    if response.is_redirect:
        raise SeerrError("Seerr's address answers with a redirect; SEERR_URL must reach Seerr without a login page")
    if response.status_code in (401, 403):
        raise SeerrError("Seerr refused the API key, or its user id does not exist")
    if response.status_code >= 400:
        raise SeerrError(f"Seerr answered with an error ({response.status_code})")
    try:
        data = response.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise SeerrError("SEERR_URL does not answer like Seerr")
    return data


def _message(response: httpx2.Response) -> str:
    try:
        data = response.json()
    except ValueError:
        return ""
    return str(data.get("message", ""))[:200] if isinstance(data, dict) else ""
