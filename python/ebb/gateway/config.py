"""What the gateway needs to know: its servers, its clients and who may start a grid event."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ebb._engine import Priority

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib


@dataclass(frozen=True)
class ServerConfig:
    url: str
    agent: str | None = None  # Reads power and sets clocks. Without one, power is estimated.


@dataclass(frozen=True)
class Client:
    name: str
    key: str
    priority: Priority  # The most urgent that its requests may be.


@dataclass(frozen=True)
class GridConfig:
    """The grid operator's OpenADR 3 server (its "VTN"), and who this site is to it."""

    url: str
    client_id: str
    client_secret: str
    site: str  # The name of this site at the grid operator.
    program: str | None = None  # Follow only the events of this program.
    token_url: str | None = None  # If the server does not say where to get a token.
    poll_seconds: float = 10.0
    callback_url: str | None = None  # The public address of this gateway, for push messages.


@dataclass(frozen=True)
class Config:
    servers: tuple[ServerConfig, ...]
    clients: tuple[Client, ...] = ()  # If there are none, anyone may send requests.
    operator_key: str | None = None  # Without it, nobody can start a grid event over HTTP.
    server_key: str | None = None  # Sent to the AI servers.
    default_priority: Priority = Priority.URGENT
    grid: GridConfig | None = None
    speed: float = 1.0  # Faster than real time, for simulated servers only.

    def __post_init__(self) -> None:
        if len(self.servers) < 2:
            raise ValueError("the gateway needs at least two servers to have any choice")
        if len({server.url for server in self.servers}) < len(self.servers):
            raise ValueError("two servers have the same url")
        if len({client.key for client in self.clients}) < len(self.clients):
            raise ValueError("two clients have the same key")


def parse_priority(name: str) -> Priority:
    try:
        return Priority[name.upper()]
    except KeyError:
        raise ValueError(f"{name!r} is not urgent, standard or flexible") from None


def _known(table: Mapping[str, Any], names: set[str], where: str) -> None:
    if unknown := set(table) - names:
        raise ValueError(f"{where}: unknown setting {min(unknown)!r}")


def require_encryption(url: str | None) -> None:
    """A secret goes to this address, so it has to be encrypted unless it stays on this machine."""
    if url is None:
        return
    parts = urlsplit(url)
    if parts.scheme != "https" and parts.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError(f"openadr: {url} does not start with https://")


def parse(text: str, environment: Mapping[str, str] = os.environ) -> Config:
    """Read a TOML configuration. Keys are never in the file, only the names of variables."""
    table = tomllib.loads(text)
    _known(
        table,
        {
            "servers",
            "clients",
            "operator_key_env",
            "server_key_env",
            "default_priority",
            "openadr",
        },
        "configuration",
    )

    def secret(name: str) -> str:
        if not (value := environment.get(name)):
            raise ValueError(f"the environment variable {name} is not set")
        return value

    servers = []
    for entry in table.get("servers", []):
        _known(entry, {"url", "agent"}, "servers")
        agent = entry.get("agent")
        servers.append(ServerConfig(entry["url"].rstrip("/"), agent.rstrip("/") if agent else None))
    clients = []
    for entry in table.get("clients", []):
        _known(entry, {"name", "key_env", "priority"}, "clients")
        priority = parse_priority(entry.get("priority", "urgent"))
        clients.append(Client(entry["name"], secret(entry["key_env"]), priority))
    grid = None
    if (entry := table.get("openadr")) is not None:
        names = {"url", "client_id", "client_secret_env", "site", "program", "token_url"}
        _known(entry, names | {"poll_seconds", "callback_url"}, "openadr")
        for name in ("url", "token_url", "callback_url"):
            require_encryption(entry.get(name))
        grid = GridConfig(
            url=entry["url"].rstrip("/"),
            client_id=entry["client_id"],
            client_secret=secret(entry["client_secret_env"]),
            site=entry["site"],
            program=entry.get("program"),
            token_url=entry.get("token_url"),
            poll_seconds=float(entry.get("poll_seconds", 10)),
            callback_url=entry.get("callback_url"),
        )
    return Config(
        servers=tuple(servers),
        clients=tuple(clients),
        operator_key=secret(table["operator_key_env"]) if "operator_key_env" in table else None,
        server_key=secret(table["server_key_env"]) if "server_key_env" in table else None,
        default_priority=parse_priority(table.get("default_priority", "urgent")),
        grid=grid,
    )


def load(path: Path) -> Config:
    return parse(path.read_text(encoding="utf-8"))
