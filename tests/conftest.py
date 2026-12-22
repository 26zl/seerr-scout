from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from fake_seerr import API_KEY, MEMBER, FakeSeerr

from seerr_scout.config import Config
from seerr_scout.scout import Scout
from seerr_scout.seerr import Seerr
from seerr_scout.terms import Terms


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("seerr_scout.seerr.RETRY_DELAY", 0)


@pytest.fixture
def fake() -> FakeSeerr:
    return FakeSeerr()


@pytest.fixture
async def seerr(fake: FakeSeerr) -> AsyncIterator[Seerr]:
    client = Seerr("http://seerr.test", API_KEY, MEMBER, transport=fake.transport())
    yield client
    await client.close()


@pytest.fixture
def terms(seerr: Seerr) -> Terms:
    return Terms(seerr)


@pytest.fixture
def config() -> Config:
    return Config(seerr_url="http://seerr.test", seerr_api_key=API_KEY, seerr_user_id=MEMBER, requests="auto")


@pytest.fixture
def scout(seerr: Seerr, config: Config) -> Scout:
    return Scout(seerr, config)
