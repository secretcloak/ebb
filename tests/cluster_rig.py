"""A small Kubernetes with machines, servers and agents, for one or more gateways."""

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from ebb.gateway.app import Gateway, create_app
from ebb.gateway.config import ClusterConfig, Config, TrainingConfig
from ebb.gateway.stand_in import StandIn
from ebb.gateway.stand_in import create_app as stand_in_app
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from gateway_rig import OPERATOR, free_port, serving, until

SERVERS = "app=vllm"
AGENTS = "app=agent"


class Kubernetes:
    """As much of the Kubernetes API as the gateway uses."""

    def __init__(self) -> None:
        self.app = FastAPI()
        self.pods: dict[str, dict[str, Any]] = {}
        self.version = 100
        self.lists = 0
        self.token = "first"
        self._watchers: list[tuple[str, asyncio.Queue[Any]]] = []
        self.app.get("/api/v1/namespaces/{space}/pods")(self._answer)
        self.lease: dict[str, Any] = {"metadata": {"name": "ebb", "resourceVersion": "1"}}
        self.down = False  # Whether it answers at all.
        path = "/apis/coordination.k8s.io/v1/namespaces/{space}/leases/ebb"
        self.app.get(path)(self._read_lease)
        self.app.put(path)(self._write_lease)

    def _check(self, request: Request) -> None:
        if self.down:
            raise HTTPException(503)
        if request.headers.get("authorization") != f"Bearer {self.token}":
            raise HTTPException(401)

    async def _read_lease(self, request: Request) -> Any:
        self._check(request)
        return self.lease

    async def _write_lease(self, request: Request) -> Any:
        self._check(request)
        new = await request.json()
        if new["metadata"]["resourceVersion"] != self.lease["metadata"]["resourceVersion"]:
            raise HTTPException(409)
        self.version += 1
        new["metadata"]["resourceVersion"] = str(self.version)
        self.lease = new
        return new

    async def _answer(
        self,
        request: Request,
        labelSelector: str,
        watch: int = 0,
        resourceVersion: int = 0,
    ) -> Any:
        self._check(request)
        if not watch:
            self.lists += 1
            found = [p for p in self.pods.values() if p["metadata"]["labels"] == labelSelector]
            return {"metadata": {"resourceVersion": str(self.version)}, "items": found}
        queue: asyncio.Queue[Any] = asyncio.Queue()
        entry = (labelSelector, queue)
        self._watchers.append(entry)

        async def changes() -> AsyncIterator[str]:
            try:
                while (change := await queue.get()) is not None:
                    yield json.dumps(change) + "\n"
            finally:
                self._watchers.remove(entry)

        return StreamingResponse(changes())

    def _tell(self, kind: str, pod: dict[str, Any]) -> None:
        self.version += 1
        pod["metadata"]["resourceVersion"] = str(self.version)
        for labels, queue in self._watchers:
            if labels == pod["metadata"]["labels"]:
                queue.put_nowait({"type": kind, "object": json.loads(json.dumps(pod))})

    def run(self, name: str, labels: str, ip: str, node: str) -> dict[str, Any]:
        pod: dict[str, Any] = {
            "metadata": {"name": name, "uid": f"uid-{name}", "labels": labels},
            "spec": {"nodeName": node, "padding": "x" * 200_000},  # A long line.
            "status": {"phase": "Pending"},
        }
        self.pods[name] = pod
        self._tell("ADDED", pod)
        pod["status"] = {"phase": "Running", "podIP": ip}
        self._tell("MODIFIED", pod)
        return pod

    def begin_to_delete(self, name: str) -> None:
        self.pods[name]["metadata"]["deletionTimestamp"] = "2026-12-28T12:00:00Z"
        self._tell("MODIFIED", self.pods[name])

    def delete(self, name: str) -> None:
        self._tell("DELETED", self.pods.pop(name))

    def forget(self) -> None:
        """What was asked to be followed is too old now."""
        for _, queue in self._watchers:
            queue.put_nowait({"type": "ERROR", "object": {"code": 410}})
            queue.put_nowait(None)


def agent_app(stand_in: StandIn, key: str) -> FastAPI:
    """An agent whose meter works, is silent, or is stuck, as ``app.state.meter`` says."""
    app = FastAPI()
    app.state.meter = "works"
    app.state.limit = 0.0  # What each GPU may draw, or 0.
    stuck_at = 0.0
    newest = 0

    def check(request: Request) -> None:
        if request.headers.get("authorization") != f"Bearer {key}":
            raise HTTPException(401)

    @app.get("/power")
    async def power(request: Request) -> dict[str, float]:
        nonlocal stuck_at
        check(request)
        stand_in.advance()
        if app.state.meter == "silent":
            raise HTTPException(503)
        if app.state.meter == "works":
            stuck_at = stand_in.joules
        return {
            "seconds": stand_in.now,
            "joules": stuck_at,
            "clock": stand_in.clock,
            "limit": app.state.limit,
        }

    @app.post("/clock")
    async def clock(request: Request) -> None:
        nonlocal newest
        check(request)
        wanted = await request.json()
        if wanted["term"] < newest:
            raise HTTPException(409)
        newest = wanted["term"]
        stand_in.set_clock(wanted["share"])
        app.state.limit = wanted.get("watts", 0.0)

    return app


class Machines:
    """AI servers with one address each, and an agent next to each of them."""

    def __init__(self, api: Kubernetes, ports: tuple[int, int]) -> None:
        self.api = api
        self._ports = ports
        self.all: dict[str, StandIn] = {}
        self.agents: dict[str, FastAPI] = {}
        self._stack = contextlib.AsyncExitStack()

    async def start_agent(self, number: int) -> StandIn:
        """Run an agent on a machine without a server."""
        stand_in: StandIn = stand_in_app(1, prefix="").state.servers[0]
        ip = f"127.0.1.{number}"
        self.agents[f"agent-{number}"] = agent = agent_app(stand_in, "agent-key")
        await self._stack.enter_async_context(serving(agent, self._ports[1], ip))
        self.api.run(f"agent-{number}", AGENTS, ip, f"node-{number}")
        return stand_in

    async def start(self, number: int, agent: bool = True) -> str:
        """Run a server on a machine of its own, and an agent next to it."""
        app = stand_in_app(1, prefix="")
        stand_in = app.state.servers[0]
        name, ip = f"vllm-{number}", f"127.0.1.{number}"
        await self._stack.enter_async_context(serving(app, self._ports[0], ip))
        if agent:
            self.agents[name] = agent_app(stand_in, "agent-key")
            await self._stack.enter_async_context(serving(self.agents[name], self._ports[1], ip))
            self.api.run(f"agent-{number}", AGENTS, ip, f"node-{number}")
        self.all[name] = stand_in
        self.api.run(name, SERVERS, ip, f"node-{number}")
        return name

    async def stop(self) -> None:
        await self._stack.aclose()


class World:
    """One gateway in a cluster."""

    def __init__(self, api: Kubernetes, gateway: Gateway, url: str, ports: tuple[int, int]) -> None:
        self.api = api
        self.gateway = gateway
        self.url = url
        self._machines = Machines(api, ports)
        self.start = self._machines.start
        self.start_agent = self._machines.start_agent
        self.stop = self._machines.stop
        self.agents = self._machines.agents

    @property
    def machines(self) -> dict[str, StandIn]:
        return self._machines.all

    @property
    def working(self) -> int:
        return len(self.gateway.fleet.working)

    @property
    def metered(self) -> int:
        return self.gateway.operator.metered


@contextlib.asynccontextmanager
async def world(
    folder: Path, servers: int, training: tuple[TrainingConfig, ...] = ()
) -> AsyncIterator[World]:
    api = Kubernetes()
    (folder / "token").write_text("first\n")
    ports = (free_port(), free_port())
    async with serving(api.app) as address:
        cluster = ClusterConfig(
            servers=SERVERS,
            agents=AGENTS,
            namespace="ai",
            agent_namespace="ebb",
            api=address,
            server_port=ports[0],
            agent_port=ports[1],
            credentials=folder,
        )
        config = Config(
            cluster=cluster, training=training, operator_key=OPERATOR, agent_key="agent-key"
        )
        app = create_app(config)
        async with serving(app) as url:
            found = World(api, app.state.gateway, url, ports)
            try:
                for number in range(1, servers + 1):
                    await found.start(number)
                await until(lambda: found.working == servers and found.metered == servers)
                yield found
            finally:
                await found.stop()
