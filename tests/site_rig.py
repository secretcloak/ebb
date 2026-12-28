"""A site with machines, servers and several copies of the gateway, each a real process."""

import asyncio
import contextlib
import json
import signal
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any

import aiohttp
from cluster_rig import AGENTS, SERVERS, Kubernetes, Machines
from ebb.gateway.config import ClusterConfig
from gateway_rig import OPERATOR, client, free_port, serving
from openai import AsyncOpenAI

COPIES = "app=ebb"


class Copy:
    def __init__(self, name: str, ip: str, port: int, http: aiohttp.ClientSession) -> None:
        self.name = name
        self.ip = ip
        self.url = f"http://{ip}:{port}"
        self.process: subprocess.Popen[bytes] | None = None
        self._http = http

    def client(self) -> AsyncOpenAI:
        return client(self.url)

    async def operate(self, method: str, path: str, **options: Any) -> tuple[int, Any]:
        headers = {"Authorization": f"Bearer {OPERATOR}"}
        async with self._http.request(
            method, self.url + path, headers=headers, timeout=aiohttp.ClientTimeout(3), **options
        ) as reply:
            return reply.status, await reply.json()

    async def metric(self, name: str) -> float:
        """A metric of this very copy, or NaN if it does not answer."""
        try:
            async with self._http.get(
                f"{self.url}/metrics", timeout=aiohttp.ClientTimeout(0.5)
            ) as reply:
                page = await reply.text()
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return float("nan")
        line = next(line for line in page.splitlines() if line.startswith(f"{name} "))
        return float(line.split()[1])

    async def is_ready(self) -> bool:
        async with self._http.get(f"{self.url}/healthz") as reply:
            return bool(reply.status == 200)

    async def leads(self) -> bool:
        return await self.metric("ebb_leading") == 1


class Site:
    """Machines, servers and a Kubernetes that outlive any copy of the gateway."""

    def __init__(self, api: Kubernetes, address: str, folder: Path, http: Any) -> None:
        self.api = api
        self.ports = (free_port(), free_port())
        self.machines = Machines(api, self.ports)
        self.copies: dict[str, Copy] = {}
        self._http = http
        self.log: Any = None  # Where the copies write, if not to the screen.
        self.grid: dict[str, Any] | None = None  # How to reach the grid operator, if there is one.
        self._cluster = ClusterConfig(
            servers=SERVERS,
            agents=AGENTS,
            copies=COPIES,
            namespace="ai",
            agent_namespace="ebb",
            api=address,
            server_port=self.ports[0],
            agent_port=self.ports[1],
            copy_port=free_port(),
            lease="ebb",
            credentials=folder,
        )

    def start(self, number: int) -> Copy:
        name, ip = f"gateway-{number}", f"127.0.2.{number}"
        self.copies[name] = copy = Copy(name, ip, self._cluster.copy_port, self._http)
        self.run(copy)
        self.api.run(name, COPIES, ip, f"node-{number}")
        return copy

    def run(self, copy: Copy) -> None:
        config = {**asdict(self._cluster), "name": copy.name}
        config["credentials"] = str(config["credentials"])
        program = Path(__file__).parent / "run_copy.py"
        line = [sys.executable, str(program), json.dumps(config), OPERATOR, copy.ip]
        if self.grid is not None:
            line.append(json.dumps(self.grid))
        copy.process = subprocess.Popen(line, stderr=self.log)

    def kill(self, copy: Copy) -> None:
        assert copy.process is not None
        copy.process.kill()
        copy.process.wait()
        del self.copies[copy.name]

    async def leader(self) -> Copy | None:
        found = [copy for copy in self.copies.values() if await copy.leads()]
        assert len(found) <= 1
        return found[0] if found else None

    async def next_leader(self, besides: Copy | None = None) -> Copy:
        end = time.monotonic() + 15
        while (found := await self.leader()) is None or found is besides:
            assert time.monotonic() < end, "nobody steers"
            await asyncio.sleep(0.05)
        return found


@contextlib.asynccontextmanager
async def site(
    folder: Path, copies: int, servers: int, grid: dict[str, Any] | None = None, log: Any = None
) -> AsyncIterator[Site]:
    api = Kubernetes()
    (folder / "token").write_text("first\n")
    async with serving(api.app) as address, aiohttp.ClientSession() as http:
        found = Site(api, address, folder, http)
        found.grid, found.log = grid, log
        try:
            for number in range(1, servers + 1):
                await found.machines.start(number)
            for number in range(1, copies + 1):
                found.start(number)
            for copy in found.copies.values():
                await eventually(lambda copy=copy: works(copy, servers))
            await found.next_leader()
            yield found
        finally:
            for copy in found.copies.values():
                if copy.process is not None:
                    copy.process.send_signal(signal.SIGCONT)
                    copy.process.kill()
                    copy.process.wait()
            await found.machines.stop()


async def works(copy: Copy, servers: int) -> bool:
    return await copy.metric('ebb_servers{state="awake"}') == servers


async def eventually(ready: Callable[[], Awaitable[bool]], seconds: float = 15) -> None:
    end = time.monotonic() + seconds
    while not await ready():
        assert time.monotonic() < end, "it never happened"
        await asyncio.sleep(0.05)
