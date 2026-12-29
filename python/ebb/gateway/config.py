"""What the gateway needs to know: its servers, its clients and who may start a grid event."""

from __future__ import annotations

import os
import socket
import sys
from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields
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
    ca_file: Path | None = None  # If the certificate of the server is not from a public authority.
    token_url: str | None = None  # If the server does not say where to get a token.
    poll_seconds: float = 10.0
    callback_url: str | None = None  # The public address of this gateway, for push messages.


@dataclass(frozen=True)
class ClusterConfig:
    """How to find the AI servers in the Kubernetes cluster in which the gateway runs."""

    servers: str  # The labels of their pods, such as "app=vllm".
    namespace: str
    agent_namespace: str
    api: str
    agents: str = "app.kubernetes.io/name=ebb,app.kubernetes.io/component=agent"
    server_port: int = 8000
    agent_port: int = 9101
    # With several copies of the gateway: the Lease object that says which of them steers, and how
    # to find the others.
    lease: str | None = None
    lease_seconds: float = 3.0  # One that is silent for this long is replaced.
    copies: str = "app.kubernetes.io/name=ebb,app.kubernetes.io/component=gateway"
    copy_port: int = 8080
    name: str = ""  # Of the pod in which this copy runs.
    credentials: Path = Path("/var/run/secrets/kubernetes.io/serviceaccount")


@dataclass(frozen=True)
class TrainingConfig:
    """A training job on machines of its own, that `ebb.training` connects to the gateway."""

    name: str
    machines: int
    agents: tuple[str, ...] = ()  # Without them, its power is estimated and it cannot be slowed.
    pods: str | None = None  # In Kubernetes: the labels of its pods, instead of agents.
    gpus: int = 8  # Of each machine.
    gpu_watts: float = 700.0  # What a GPU may draw on a normal day.
    watts: float = 7920.0  # Of a machine that trains.
    holding_watts: float = 2276.0  # Of a machine whose job is paused.
    step_seconds: float = 5.0

    def __post_init__(self) -> None:
        if self.machines < 1 or self.step_seconds <= 0:
            raise ValueError(f"training: {self.name} needs a machine, and steps take some time")
        if not 0 < self.holding_watts < self.watts:
            raise ValueError(f"training: {self.name} has to use less power while it is paused")


@dataclass(frozen=True)
class BuildingSettings:
    """Power losses and cooling, if the limit of the grid counts for them too.

    A setting that is None is left at the default of the engine.
    """

    rated_watts: float  # The most that all machines draw.
    fixed_loss: float | None = None
    loss_share: float | None = None
    pump_share: float | None = None
    heat_per_watt: float | None = None
    delay_seconds: float | None = None
    water_joules_per_kelvin: float | None = None
    band_kelvin: float | None = None
    unload_seconds: float | None = None
    most_warmer_kelvin: float = 0.0  # The operator has to allow it.

    def numbers(self) -> dict[str, float]:
        """All settings that are there."""
        return {name: float(value) for name, value in asdict(self).items() if value is not None}


@dataclass(frozen=True)
class BatterySettings:
    """A battery whose own controls can be told when to help."""

    most_watts: float  # That it can give or take.
    capacity_watt_hours: float
    own_watts: float | None = None  # That it needs for itself. None: the default of the engine.

    def __post_init__(self) -> None:
        if self.most_watts <= 0 or self.capacity_watt_hours <= 0:
            raise ValueError("battery: it needs some power and some energy")


@dataclass(frozen=True)
class AgreedSlowdown:
    """How many times longer answers may take during an event, because users agreed to it."""

    urgent: float = 1.0
    standard: float = 1.0
    flexible: float = 1.0

    def __post_init__(self) -> None:
        for field in fields(self):
            value = getattr(self, field.name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not 1 <= value <= 10
            ):
                raise ValueError(f"agreed_slowdown.{field.name} has to be a number from 1 to 10")


@dataclass(frozen=True)
class Config:
    servers: tuple[ServerConfig, ...] = ()
    clients: tuple[Client, ...] = ()  # If there are none, anyone may send requests.
    operator_key: str | None = None  # Without it, nobody can start a grid event over HTTP.
    server_key: str | None = None  # Sent to the AI servers.
    agent_key: str | None = None  # Sent to the agents.
    copies_key: str | None = None  # Copies of the gateway know each other by it.
    training: tuple[TrainingConfig, ...] = ()  # The most important job first.
    training_key: str | None = None  # Training jobs identify themselves with it.
    building: BuildingSettings | None = None  # Without it, only the machines count.
    building_key: str | None = None  # The building management system identifies itself with it.
    battery: BatterySettings | None = None
    battery_key: str | None = None  # The controls of the battery identify themselves with it.
    plan_ahead: bool = True  # Where there is more than AI servers. Otherwise it changes nothing.
    agreed_slowdown: AgreedSlowdown = AgreedSlowdown()
    default_priority: Priority = Priority.URGENT
    grid: GridConfig | None = None
    cluster: ClusterConfig | None = None  # Look for servers in Kubernetes.
    speed: float = 1.0  # Faster than real time, for simulated servers only.

    def __post_init__(self) -> None:
        if self.cluster is None and len(self.servers) < 2:
            raise ValueError("the gateway needs at least two servers to have any choice")
        if len({server.url for server in self.servers}) < len(self.servers):
            raise ValueError("two servers have the same url")
        if len({client.key for client in self.clients}) < len(self.clients):
            raise ValueError("two clients have the same key")
        if len({job.name for job in self.training}) < len(self.training):
            raise ValueError("two training jobs have the same name")
        if self.cluster is None and any(job.pods is not None for job in self.training):
            raise ValueError("training: pods can only be found in Kubernetes")
        if self.cluster is not None and self.cluster.lease is not None and not self.copies_key:
            raise ValueError("several copies of the gateway need a copies_key")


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
            "agent_key_env",
            "copies_key_env",
            "training",
            "training_key_env",
            "building",
            "building_key_env",
            "battery",
            "battery_key_env",
            "plan_ahead",
            "agreed_slowdown",
            "default_priority",
            "openadr",
            "kubernetes",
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
        _known(entry, names | {"poll_seconds", "callback_url", "ca_file"}, "openadr")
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
            ca_file=Path(entry["ca_file"]) if "ca_file" in entry else None,
        )
    training = []
    for entry in table.get("training", []):
        _known(entry, {field.name for field in fields(TrainingConfig)}, "training")
        agents = tuple(url.rstrip("/") for url in entry.get("agents", []))
        training.append(TrainingConfig(**{**entry, "agents": agents}))
    building = None
    if (entry := table.get("building")) is not None:
        _known(entry, {field.name for field in fields(BuildingSettings)}, "building")
        building = BuildingSettings(**entry)
    battery = None
    if (entry := table.get("battery")) is not None:
        _known(entry, {field.name for field in fields(BatterySettings)}, "battery")
        battery = BatterySettings(**entry)
    agreed = table.get("agreed_slowdown", {})
    _known(agreed, {field.name for field in fields(AgreedSlowdown)}, "agreed_slowdown")
    cluster = None
    if (entry := table.get("kubernetes")) is not None:
        names = {"servers", "namespace", "server_port", "agents", "agent_port", "agent_namespace"}
        _known(entry, names | {"lease", "lease_seconds", "copies", "copy_port"}, "kubernetes")
        cluster = _cluster(entry, environment)
    return Config(
        servers=tuple(servers),
        clients=tuple(clients),
        operator_key=secret(table["operator_key_env"]) if "operator_key_env" in table else None,
        server_key=secret(table["server_key_env"]) if "server_key_env" in table else None,
        agent_key=secret(table["agent_key_env"]) if "agent_key_env" in table else None,
        copies_key=secret(table["copies_key_env"]) if "copies_key_env" in table else None,
        training=tuple(training),
        training_key=secret(table["training_key_env"]) if "training_key_env" in table else None,
        building=building,
        building_key=secret(table["building_key_env"]) if "building_key_env" in table else None,
        battery=battery,
        battery_key=secret(table["battery_key_env"]) if "battery_key_env" in table else None,
        plan_ahead=_yes_or_no(table, "plan_ahead", True),
        agreed_slowdown=AgreedSlowdown(**agreed),
        default_priority=parse_priority(table.get("default_priority", "urgent")),
        grid=grid,
        cluster=cluster,
    )


def _yes_or_no(table: dict[str, Any], name: str, default: bool) -> bool:
    if not isinstance(value := table.get(name, default), bool):
        raise ValueError(f"{name} has to be true or false")
    return value


def _cluster(entry: dict[str, Any], environment: Mapping[str, str]) -> ClusterConfig:
    if "KUBERNETES_SERVICE_HOST" not in environment:
        raise ValueError("kubernetes: the gateway does not run inside a cluster")
    host = environment["KUBERNETES_SERVICE_HOST"]
    own = (ClusterConfig.credentials / "namespace").read_text().strip()
    port = environment.get("KUBERNETES_SERVICE_PORT", "443")
    return ClusterConfig(
        api=f"https://{f'[{host}]' if ':' in host else host}:{port}",
        name=socket.gethostname(),
        **{"namespace": own, "agent_namespace": own, **entry},
    )


def load(path: Path) -> Config:
    return parse(path.read_text(encoding="utf-8"))
