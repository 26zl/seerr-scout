"""What the client uses, and what the fake allows, against Seerr's own API description."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from fake_seerr import ALLOWED

DESCRIPTION = os.environ.get("SEERR_API_DESCRIPTION", "")
READ = {
    **{path: names for path, names in ALLOWED.items() if path != "/recommendations"},
    "/movie/{}/recommendations": ALLOWED["/recommendations"],
    "/tv/{}/recommendations": ALLOWED["/recommendations"],
    "/movie/{}": set(),
    "/tv/{}": set(),
    "/movie/{}/ratingscombined": set(),
    "/tv/{}/ratings": set(),
    "/person/{}/combined_credits": set(),
    "/user/{}/quota": set(),
    "/auth/me": set(),
    "/status": set(),
}

pytestmark = pytest.mark.skipif(not DESCRIPTION, reason="SEERR_API_DESCRIPTION names no file")


@pytest.fixture(scope="module")
def paths() -> dict[str, Any]:
    described = yaml.safe_load(Path(DESCRIPTION).read_text(encoding="utf-8"))["paths"]
    return {re.sub(r"\{.*?\}", "{}", path): methods for path, methods in described.items()}


@pytest.mark.parametrize("path", sorted(READ))
def test_every_read_is_described(paths: dict[str, Any], path: str) -> None:
    parameters = paths[path]["get"].get("parameters", [])
    assert {parameter["name"] for parameter in parameters if parameter["in"] == "query"} >= READ[path]


def test_the_scores_are_described(paths: dict[str, Any]) -> None:
    def answered(path: str) -> Any:
        return paths[path]["get"]["responses"]["200"]["content"]["application/json"]["schema"]["properties"]

    film = answered("/movie/{}/ratingscombined")
    assert "criticsScore" in film["imdb"]["properties"]
    assert {"criticsScore", "audienceScore"} <= set(film["rt"]["properties"])
    # Seerr sends what the audience says of a series too, but does not promise it.
    assert "criticsScore" in answered("/tv/{}/ratings")


def test_a_request_is_described(paths: dict[str, Any]) -> None:
    body = paths["/request"]["post"]["requestBody"]["content"]["application/json"]["schema"]
    assert {"mediaType", "mediaId", "seasons"} <= set(body["properties"])
    assert set(body["required"]) <= {"mediaType", "mediaId"}
