from __future__ import annotations

from pathlib import Path

import pytest

from seerr_scout.config import Config, ConfigError, load

KEY, TOKEN = "k" * 40, "t" * 40
BASE = {"SEERR_URL": "http://seerr:5055", "SEERR_API_KEY": KEY, "SEERR_USER_ID": "2"}


def test_three_settings_are_enough_for_stdio() -> None:
    config = load(BASE, http=False)
    assert (config.seerr_url, config.seerr_user_id, config.requests) == ("http://seerr:5055", 2, "ask")
    assert (config.host, config.port, config.max_per_call, config.max_per_day) == ("127.0.0.1", 5056, 10, 30)


def test_http_needs_a_token() -> None:
    with pytest.raises(ConfigError, match=r"SCOUT_TOKEN .* is missing"):
        load(BASE, http=True)
    assert load(BASE | {"SCOUT_TOKEN": TOKEN}, http=True).token == TOKEN


def test_every_problem_is_reported_at_once() -> None:
    with pytest.raises(ConfigError) as caught:
        load({"SEERR_URL": "seerr", "SCOUT_REQUESTS": "yes", "SCOUT_PORT": "0"}, http=True)
    lines = str(caught.value).splitlines()
    assert [line.split()[0] for line in lines] == [
        "SEERR_URL", "SEERR_API_KEY", "SEERR_USER_ID", "SCOUT_REQUESTS", "SCOUT_PORT", "SCOUT_TOKEN",
    ]  # fmt: skip


@pytest.mark.parametrize("url", ["http://seerr:5055/", "http://seerr:5055/api/v1", "http://seerr:5055/api/v1/"])
def test_the_address_may_be_written_several_ways(url: str) -> None:
    assert load(BASE | {"SEERR_URL": url}, http=False).seerr_url == "http://seerr:5055"


@pytest.mark.parametrize("url", ["", "seerr:5055", "ftp://seerr", "http://me:secret@seerr:5055", "http://seerr?x=1"])
def test_other_addresses_are_refused(url: str) -> None:
    with pytest.raises(ConfigError, match="SEERR_URL"):
        load(BASE | {"SEERR_URL": url}, http=False)


@pytest.mark.parametrize("user", ["", "0", "-1", "1.5", "me", "\u0661"])
def test_the_user_must_be_named(user: str) -> None:
    with pytest.raises(ConfigError, match="SEERR_USER_ID must be a whole number"):
        load(BASE | {"SEERR_USER_ID": user}, http=False)


def test_secrets_can_come_from_files(tmp_path: Path) -> None:
    (tmp_path / "key").write_text(KEY + "\n")
    env = {name: value for name, value in BASE.items() if name != "SEERR_API_KEY"}
    assert load(env | {"SEERR_API_KEY_FILE": str(tmp_path / "key")}, http=False).seerr_api_key == KEY
    with pytest.raises(ConfigError, match="not both"):
        load(BASE | {"SEERR_API_KEY_FILE": str(tmp_path / "key")}, http=False)
    with pytest.raises(ConfigError, match="cannot be read: FileNotFoundError"):
        load(env | {"SEERR_API_KEY_FILE": str(tmp_path / "missing")}, http=False)


@pytest.mark.parametrize("token", ["short", "with a space in it, and long enough", "\u00e6" * 40])
def test_a_token_that_is_weak_or_cannot_be_sent_is_refused(token: str) -> None:
    with pytest.raises(ConfigError, match="SCOUT_TOKEN"):
        load(BASE | {"SCOUT_TOKEN": token}, http=True)


def test_secrets_are_in_neither_errors_nor_the_settings_text() -> None:
    config = load(BASE | {"SCOUT_TOKEN": TOKEN}, http=True)
    assert KEY not in repr(config)
    assert TOKEN not in repr(config)
    with pytest.raises(ConfigError) as caught:
        load(BASE | {"SEERR_API_KEY": KEY + " x", "SCOUT_TOKEN": "t" * 31}, http=True)
    assert KEY not in str(caught.value)
    assert "t" * 31 not in str(caught.value)


def test_lists_are_split_at_commas() -> None:
    config = load(BASE | {"SCOUT_ALLOWED_HOSTS": "scout.lan, scout:5056,,"}, http=False)
    assert config.allowed_hosts == ("scout.lan", "scout:5056")
    assert Config("http://x", KEY, 1).allowed_hosts == ()
