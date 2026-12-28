"""The gateway in Kubernetes: servers and machines come, go and fail."""

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import aiohttp
import pytest
from ebb._engine import Settings
from ebb.gateway.app import Gateway, create_app
from ebb.gateway.config import ClusterConfig, Config, parse
from ebb.gateway.servers import State
from ebb.gateway.stand_in import StandIn
from ebb.gateway.stand_in import create_app as stand_in_app
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from gateway_rig import OPERATOR, Rig, free_port, serving, until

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

    async def _answer(
        self,
        request: Request,
        labelSelector: str,
        watch: int = 0,
        resourceVersion: int = 0,
    ) -> Any:
        if request.headers.get("authorization") != f"Bearer {self.token}":
            raise HTTPException(401)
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
    app = FastAPI()

    def check(request: Request) -> None:
        if request.headers.get("authorization") != f"Bearer {key}":
            raise HTTPException(401)

    @app.get("/power")
    async def power(request: Request) -> dict[str, float]:
        check(request)
        stand_in.advance()
        return {"seconds": stand_in.now, "joules": stand_in.joules, "clock": stand_in.clock}

    @app.post("/clock")
    async def clock(request: Request) -> None:
        check(request)
        stand_in.set_clock((await request.json())["share"])

    return app


class World:
    """A cluster with one address for each pod."""

    def __init__(self, api: Kubernetes, gateway: Gateway, url: str, ports: tuple[int, int]) -> None:
        self.api = api
        self.gateway = gateway
        self.url = url
        self._ports = ports
        self.machines: dict[str, StandIn] = {}
        self._stack = contextlib.AsyncExitStack()

    async def start(self, number: int, agent: bool = True) -> str:
        """Run a server on a machine of its own, and an agent next to it."""
        app = stand_in_app(1, prefix="")
        stand_in = app.state.servers[0]
        name, ip = f"vllm-{number}", f"127.0.1.{number}"
        await self._stack.enter_async_context(serving(app, self._ports[0], ip))
        if agent:
            await self._stack.enter_async_context(
                serving(agent_app(stand_in, "agent-key"), self._ports[1], ip)
            )
            self.api.run(f"agent-{number}", AGENTS, ip, f"node-{number}")
        self.machines[name] = stand_in
        self.api.run(name, SERVERS, ip, f"node-{number}")
        return name

    async def stop(self) -> None:
        await self._stack.aclose()

    @property
    def working(self) -> int:
        return len(self.gateway.fleet.working)

    @property
    def metered(self) -> int:
        return self.gateway.operator.metered


@contextlib.asynccontextmanager
async def world(folder: Path, servers: int) -> AsyncIterator[World]:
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
        app = create_app(Config(cluster=cluster, operator_key=OPERATOR, agent_key="agent-key"))
        async with serving(app) as url:
            found = World(api, app.state.gateway, url, ports)
            try:
                for number in range(1, servers + 1):
                    await found.start(number)
                await until(lambda: found.working == servers and found.metered == servers)
                yield found
            finally:
                await found.stop()


def test_servers_are_found_and_measured(tmp_path: Path) -> None:
    async def main() -> None:
        async with world(tmp_path, 3) as w:
            # Three idle servers draw 640 W each.
            await until(lambda: w.gateway.operator.watts == pytest.approx(1920, rel=0.01))
            slow = Settings()
            slow.pooled = True
            slow.urgent_servers = 1
            slow.standard_servers = 2
            slow.standard_clock = 0.6
            w.gateway.fleet.apply(slow)
            await until(
                lambda: sorted(round(s.clock, 2) for s in w.machines.values()) == [0.6, 0.6, 1]
            )

    asyncio.run(main())


def test_a_server_that_leaves_finishes_its_work(tmp_path: Path) -> None:
    async def main() -> None:
        async with world(tmp_path, 2) as w, aiohttp.ClientSession() as http:
            client = Rig(w.gateway, w.url, "", http).client()
            stream = await client.chat.completions.create(
                model="any",
                messages=[{"role": "user", "content": "Hello"}],
                max_tokens=100,
                stream=True,
            )
            await anext(stream)
            busy = next(s for s in w.gateway.fleet.servers if s.jobs)
            number = busy.url.split(":")[1].rsplit(".", 1)[1]
            w.api.begin_to_delete(f"vllm-{number}")
            await until(lambda: busy.state is State.LEAVING)
            assert w.working == 1
            assert busy in w.gateway.fleet.servers  # Its power still counts.
            assert [chunk async for chunk in stream][-1].choices[0].finish_reason == "length"
            w.api.delete(f"vllm-{number}")
            await until(lambda: busy not in w.gateway.fleet.servers)
            # The machine is still on, and still measured.
            await until(lambda: w.gateway.operator.watts == pytest.approx(1280, rel=0.01))

    asyncio.run(main())


def test_new_servers_join_and_failures_of_kubernetes_change_nothing(tmp_path: Path) -> None:
    async def main() -> None:
        async with world(tmp_path, 2) as w:
            w.api.token = "second"  # Kubernetes replaced the token, and the list has to be new.
            w.api.forget()
            await asyncio.sleep(0.5)
            assert w.working == 2
            await w.start(3)
            (tmp_path / "token").write_text("second\n")
            await until(lambda: w.working == 3)
            assert w.api.lists > 2

    asyncio.run(main())


def test_a_server_works_without_an_agent(tmp_path: Path) -> None:
    async def main() -> None:
        async with world(tmp_path, 2) as w:
            await w.start(3, agent=False)
            await until(lambda: w.working == 3)
            await until(lambda: w.gateway.operator.watts == pytest.approx(1920, rel=0.01))
            assert w.metered == 2
            w.api.delete("agent-1")
            await until(lambda: w.metered == 1)
            assert w.working == 3

    asyncio.run(main())


def test_two_servers_on_one_machine_are_counted_once(tmp_path: Path) -> None:
    async def main() -> None:
        async with world(tmp_path, 2) as w:
            pod = w.api.pods["vllm-2"]
            w.api.delete("vllm-2")
            await until(lambda: w.working == 1)
            pod["metadata"]["uid"] = "another"
            pod["spec"]["nodeName"] = "node-1"
            w.api.pods["vllm-2"] = pod
            w.api._tell("ADDED", pod)
            await until(lambda: w.working == 2)
            agent = w.gateway.fleet.servers[0].agent
            assert agent is not None
            assert len(agent.servers) == 2
            # Two machines with 640 W each, whoever lives on them.
            await until(lambda: w.gateway.operator.watts == pytest.approx(1280, rel=0.01))
            slow = Settings()
            slow.pooled = True
            slow.urgent_servers = slow.standard_servers = 1
            slow.standard_clock = 0.6
            w.gateway.fleet.apply(slow)
            await asyncio.sleep(0.5)
            # The urgent server needs its speed, so the machine stays fast.
            assert w.machines["vllm-1"].clock == 1

    asyncio.run(main())


def test_the_configuration_needs_a_cluster() -> None:
    with pytest.raises(ValueError, match="inside a cluster"):
        parse('[kubernetes]\nservers = "app=vllm"\n', {})
    with pytest.raises(ValueError, match="unknown setting"):
        parse('[kubernetes]\nserver = "app=vllm"\n', {})
