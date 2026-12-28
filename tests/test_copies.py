"""Several copies of the gateway, each a real process that can be killed or frozen."""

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
HELLO: Any = [{"role": "user", "content": "How do tides work? " * 20}]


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
        copy = Copy(name, ip, self._cluster.copy_port, self._http)
        config = {**asdict(self._cluster), "name": name}
        config["credentials"] = str(config["credentials"])
        program = Path(__file__).parent / "run_copy.py"
        copy.process = subprocess.Popen(
            [sys.executable, str(program), json.dumps(config), OPERATOR, ip]
        )
        self.copies[name] = copy
        self.api.run(name, COPIES, ip, f"node-{number}")
        return copy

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
async def site(folder: Path, copies: int, servers: int) -> AsyncIterator[Site]:
    api = Kubernetes()
    (folder / "token").write_text("first\n")
    async with serving(api.app) as address, aiohttp.ClientSession() as http:
        found = Site(api, address, folder, http)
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


async def knows(copy: Copy, leader: Copy) -> bool:
    """Whether the copy has heard from the one that steers, and can pass questions on to it."""
    status, body = await copy.operate("GET", "/ebb/status")
    return status == 200 and body["copies"]["leader"] == leader.name


async def eventually(ready: Callable[[], Awaitable[bool]], seconds: float = 15) -> None:
    end = time.monotonic() + seconds
    while not await ready():
        assert time.monotonic() < end, "it never happened"
        await asyncio.sleep(0.05)


async def ask(copy: Copy, tokens: int = 5, tier: Any = "priority") -> Any:
    return await copy.client().chat.completions.create(
        model="any", messages=HELLO, max_tokens=tokens, service_tier=tier
    )


def test_all_copies_answer_and_one_steers(tmp_path: Path) -> None:
    async def main() -> None:
        async with site(tmp_path, copies=3, servers=4) as s:
            leader = await s.next_leader()
            others = [copy for copy in s.copies.values() if copy is not leader]
            for copy in others:
                await eventually(lambda copy=copy: knows(copy, leader))
            for copy in s.copies.values():
                assert (await ask(copy)).usage.completion_tokens == 5
                # Every copy can say how things are, whichever is asked.
                status, body = await copy.operate("GET", "/ebb/status")
                assert status == 200
                assert body["copies"]["leader"] == leader.name
                assert body["copies"]["leads"]
                assert len(body["copies"]["others"]) == 2
            # An event that is started at one copy holds flexible requests at all of them.
            status, body = await others[0].operate(
                "POST", "/ebb/event", json={"watts": 2100, "minutes": 5}
            )
            assert status == 201, body
            await asyncio.sleep(1.5)  # The controller looks once a second.
            held = [asyncio.create_task(ask(copy, tier="flex")) for copy in others for _ in "123"]
            for copy in s.copies.values():
                await eventually(lambda copy=copy: is_at(copy, "ebb_event_active", 1))
                await eventually(lambda copy=copy: is_at(copy, "ebb_held_requests", 6))
                assert (await ask(copy)).usage.completion_tokens == 5
            assert not any(task.done() for task in held)
            assert (await others[1].operate("DELETE", "/ebb/event"))[0] == 200
            assert len(await asyncio.gather(*held)) == 6

    asyncio.run(main())


async def is_at(copy: Copy, name: str, value: float) -> bool:
    return await copy.metric(name) == value


def test_a_killed_leader_is_replaced_during_an_event(tmp_path: Path) -> None:
    async def main() -> None:
        async with site(tmp_path, copies=3, servers=4) as s:
            leader = await s.next_leader()
            await asyncio.sleep(3)
            await leader.operate("POST", "/ebb/event", json={"watts": 2100, "minutes": 5})
            others = [copy for copy in s.copies.values() if copy is not leader]
            await asyncio.sleep(1.5)
            held = [asyncio.create_task(ask(copy, tier="flex")) for copy in others]
            long = [asyncio.create_task(ask(copy, tokens=300)) for copy in others]
            await asyncio.sleep(0.5)
            s.kill(leader)
            died = time.monotonic()
            successor = await s.next_leader()
            assert time.monotonic() - died < 5
            # Nobody at the other copies has noticed anything.
            for answer in await asyncio.gather(*long):
                assert answer.usage.completion_tokens == 300
            status, body = await successor.operate("GET", "/ebb/status")
            assert status == 200
            assert body["phase"] == "event"
            assert body["target_watts"] == 2100
            assert 285 < body["seconds_left"] < 300
            assert not any(task.done() for task in held)
            await others[0].operate("DELETE", "/ebb/event")
            await asyncio.gather(*held)

    asyncio.run(main())


def test_a_frozen_leader_does_no_harm_when_it_wakes_up(tmp_path: Path) -> None:
    async def main() -> None:
        async with site(tmp_path, copies=2, servers=3) as s:
            leader = await s.next_leader()
            assert leader.process is not None
            leader.process.send_signal(signal.SIGSTOP)
            successor = await s.next_leader(besides=leader)
            term = s.api.lease["spec"]["leaseTransitions"]
            leader.process.send_signal(signal.SIGCONT)
            await asyncio.sleep(2)
            assert await s.leader() is successor
            assert s.api.lease["spec"]["leaseTransitions"] == term
            status, body = await leader.operate("GET", "/ebb/status")
            assert status == 200
            assert body["copies"]["leader"] == successor.name

    asyncio.run(main())


def test_a_new_copy_takes_no_requests_before_it_knows_the_rules(tmp_path: Path) -> None:
    async def main() -> None:
        async with site(tmp_path, copies=2, servers=2) as s:
            leader = await s.next_leader()
            assert leader.process is not None
            leader.process.send_signal(signal.SIGSTOP)
            new = s.start(3)
            await eventually(lambda: works(new, 2))
            # It has found the servers, but it cannot know which of them are about to sleep.
            assert not await new.is_ready()
            other = await s.next_leader(besides=leader)
            await eventually(lambda: new.is_ready())
            assert await knows(new, other) or await new.leads()

    asyncio.run(main())


def test_steering_goes_on_without_kubernetes(tmp_path: Path) -> None:
    async def main() -> None:
        async with site(tmp_path, copies=2, servers=5) as s:
            leader = await s.next_leader()
            s.api.down = True
            await asyncio.sleep(5)
            assert await s.leader() is leader
            await leader.operate("POST", "/ebb/event", json={"watts": 2500, "minutes": 60})
            await eventually(lambda: some_sleep(leader))
            s.api.down = False
            await asyncio.sleep(2)
            assert await s.leader() is leader
            assert s.api.lease["spec"]["holderIdentity"] == leader.name

    asyncio.run(main())


async def some_sleep(copy: Copy) -> bool:
    return await copy.metric('ebb_servers{state="asleep"}') > 0


def test_a_leader_that_stops_hands_over_at_once(tmp_path: Path) -> None:
    async def main() -> None:
        async with site(tmp_path, copies=2, servers=3) as s:
            leader = await s.next_leader()
            busy = asyncio.create_task(ask(leader, tokens=150))
            await asyncio.sleep(0.5)
            s.api.begin_to_delete(leader.name)
            assert leader.process is not None
            leader.process.terminate()
            left = time.monotonic()
            successor = await s.next_leader(besides=leader)
            assert time.monotonic() - left < 2
            assert (await ask(successor)).usage.completion_tokens == 5
            assert (await busy).usage.completion_tokens == 150  # It finishes what it has begun.

    asyncio.run(main())
