"""Settings, read from the environment once at start."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, cast, get_args
from urllib.parse import urlsplit

RequestMode = Literal["ask", "auto", "dry-run", "off"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]

MIN_TOKEN_LENGTH = 32


class ConfigError(Exception):
    """Settings are missing or unusable. The text names every one of them."""


@dataclass(frozen=True)
class Config:
    seerr_url: str
    seerr_api_key: str = field(repr=False)
    seerr_user_id: int
    requests: RequestMode = "ask"
    max_per_call: int = 10
    max_per_day: int = 30
    host: str = "127.0.0.1"
    port: int = 5056
    token: str = field(default="", repr=False)
    allowed_hosts: tuple[str, ...] = ()
    allowed_origins: tuple[str, ...] = ()
    log_level: LogLevel = "INFO"


class Reader:
    """Reads settings and collects every problem, so one start shows them all."""

    def __init__(self, env: Mapping[str, str]) -> None:
        self._env = env
        self.names: list[str] = []
        self.problems: list[str] = []

    def text(self, name: str, default: str = "") -> str:
        self.names.append(name)
        return self._env.get(name, "").strip() or default

    def url(self, name: str) -> str:
        value = self.text(name).rstrip("/").removesuffix("/api/v1")
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            self.problems.append(f"{name} must be Seerr's address, for example http://seerr:5055")
        elif parts.username or parts.query or parts.fragment:
            self.problems.append(f"{name} must hold no credentials, query or fragment")
        return value

    def secret(self, name: str, *, required: bool, min_length: int = 1) -> str:
        value, path = self.text(name), self.text(f"{name}_FILE")
        if value and path:
            self.problems.append(f"set {name} or {name}_FILE, not both")
        elif path:
            try:
                value = Path(path).read_text(encoding="utf-8").strip()
            except (OSError, UnicodeDecodeError) as error:
                self.problems.append(f"{name}_FILE cannot be read: {type(error).__name__}")
                return ""
        if not value:
            if required:
                self.problems.append(f"{name} (or {name}_FILE) is missing")
        elif not value.isascii() or not value.isprintable() or " " in value:
            self.problems.append(f"{name} holds a space or a character that cannot be sent in a header")
        elif len(value) < min_length:
            self.problems.append(f"{name} must be at least {min_length} characters")
        return value

    def number(self, name: str, default: int | None, low: int, high: int) -> int:
        value = self.text(name)
        if not value and default is not None:
            return default
        if value.isascii() and value.isdigit() and low <= int(value) <= high:
            return int(value)
        self.problems.append(f"{name} must be a whole number from {low} to {high}")
        return low

    def choice(self, name: str, options: tuple[str, ...]) -> str:
        value = self.text(name, options[0])
        if value not in options:
            self.problems.append(f"{name} must be one of: {', '.join(options)}")
        return value

    def many(self, name: str) -> tuple[str, ...]:
        return tuple(part.strip() for part in self.text(name).split(",") if part.strip())


def read(env: Mapping[str, str], *, http: bool) -> tuple[Config, Reader]:
    reader = Reader(env)
    levels = ("INFO", *(level for level in get_args(LogLevel) if level != "INFO"))
    config = Config(
        seerr_url=reader.url("SEERR_URL"),
        seerr_api_key=reader.secret("SEERR_API_KEY", required=True),
        seerr_user_id=reader.number("SEERR_USER_ID", None, 1, 2**31 - 1),
        requests=cast(RequestMode, reader.choice("SCOUT_REQUESTS", get_args(RequestMode))),
        max_per_call=reader.number("SCOUT_MAX_PER_CALL", 10, 1, 50),
        max_per_day=reader.number("SCOUT_MAX_PER_DAY", 30, 1, 1000),
        host=reader.text("SCOUT_HOST", "127.0.0.1"),
        port=reader.number("SCOUT_PORT", 5056, 1, 65535),
        token=reader.secret("SCOUT_TOKEN", required=http, min_length=MIN_TOKEN_LENGTH),
        allowed_hosts=reader.many("SCOUT_ALLOWED_HOSTS"),
        allowed_origins=reader.many("SCOUT_ALLOWED_ORIGINS"),
        log_level=cast(LogLevel, reader.choice("SCOUT_LOG_LEVEL", levels)),
    )
    return config, reader


def load(env: Mapping[str, str], *, http: bool) -> Config:
    config, reader = read(env, http=http)
    if reader.problems:
        raise ConfigError("\n".join(reader.problems))
    return config
