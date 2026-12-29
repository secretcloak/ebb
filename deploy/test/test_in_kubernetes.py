"""Ebb in a real Kubernetes cluster, through a grid event in which a server dies.

It needs a cluster in which the chart is installed with `values.yaml`, as in docs/kubernetes.md:

    pytest deploy/test
"""

import asyncio
import base64
import contextlib
import json
import re
import socket
import subprocess
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import aiohttp
import pytest
from ebb._engine import Replay
from ebb.gateway.traffic import play

ROOT = Path(__file__).parents[2]
SERVERS = 4
CUT = 0.15
STEP = 80  # Seconds in each half of the event.


def kubectl(*words: str, space: str = "ebb") -> str:
    done = subprocess.run(["kubectl", "-n", space, *words], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout


def pods(part: str) -> list[dict[str, Any]]:
    found = kubectl("get", "pods", "-o", "json", "-l", f"app.kubernetes.io/component={part}")
    items: list[dict[str, Any]] = json.loads(found)["items"]
    return items


@contextlib.contextmanager
def tunnel(target: str) -> Iterator[str]:
    """A way into the cluster, to one pod."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    process = subprocess.Popen(["kubectl", "-n", "ebb", "port-forward", target, f"{port}:http"])
    try:
        # It took more than ten seconds on a busy machine once.
        for _ in range(600):
            with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", port)):
                break
            assert process.poll() is None, "kubectl gave up on the way into the cluster"
            time.sleep(0.1)
        else:
            raise TimeoutError(f"no way to {target} after a minute")
        yield f"http://127.0.0.1:{port}"
    finally:
        process.terminate()


@pytest.fixture(scope="module")
def gateway() -> Iterator[str]:
    with tunnel("svc/ebb") as address:
        yield address


def steering() -> str:
    """The copy of the gateway that steers."""
    return kubectl("get", "lease", "ebb", "-o", "jsonpath={.spec.holderIdentity}")


class Watcher:
    """Asks the gateway for its state once a second."""

    def __init__(self, http: aiohttp.ClientSession, url: str) -> None:
        self._http = http
        self._url = f"{url}/ebb/status"
        encoded = kubectl("get", "secret", "ebb", "-o", "jsonpath={.data.operator-key}")
        self._headers = {"Authorization": f"Bearer {base64.b64decode(encoded).decode()}"}
        self._metrics = f"{url}/metrics"
        self.seen: list[tuple[float, dict[str, Any]]] = []
        self.watts: list[tuple[float, float]] = []

    async def look(self) -> dict[str, Any]:
        async with self._http.get(self._url, headers=self._headers) as reply:
            reply.raise_for_status()
            status: dict[str, Any] = await reply.json()
        self.seen.append((time.time(), status))
        return status

    async def run(self) -> None:
        while True:
            # For a moment, nobody may know how things are. The power goes on.
            with contextlib.suppress(aiohttp.ClientResponseError):
                await self.look()
            async with self._http.get(self._metrics) as reply:
                (watts,) = re.findall(r"^ebb_power_watts (.*)$", await reply.text(), re.M)
            self.watts.append((time.time(), float(watts)))
            await asyncio.sleep(1)

    def average(self, start: float, end: float) -> float:
        watts = [watts for moment, watts in self.watts if start <= moment < end]
        assert len(watts) > 0.9 * (end - start) - 2
        return sum(watts) / len(watts)


@contextlib.asynccontextmanager
async def watching(url: str) -> AsyncIterator[Watcher]:
    async with aiohttp.ClientSession() as http:
        watcher = Watcher(http, url)
        task = asyncio.create_task(watcher.run())
        try:
            yield watcher
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


def test_every_server_is_found_and_measured(gateway: str) -> None:
    async def main() -> None:
        async with aiohttp.ClientSession() as http:
            status = await Watcher(http, gateway).look()
            assert [server["state"] for server in status["servers"]] == ["awake"] * SERVERS
            assert status["metered_servers"] == SERVERS

    asyncio.run(main())


def test_nobody_else_reaches_the_servers_or_the_secrets() -> None:
    (pod, *_) = pods("stand-in")
    address = f"http://{pod['status']['podIP']}:8000/health"
    ask = f"import urllib.request; print(urllib.request.urlopen({address!r}, timeout=4).status)"
    options = ("--image=ebb:test", "--image-pull-policy=Never", "--restart=Never", "--rm", "-i")
    command = ("--command", "--", "python", "-c", ask)
    done = subprocess.run(
        ["kubectl", "-n", "default", "run", "stranger", *options, *command],
        capture_output=True,
        text=True,
    )
    assert "TimeoutError" in done.stdout + done.stderr or "timed out" in done.stdout + done.stderr
    account = "--as=system:serviceaccount:ebb:ebb"
    for forbidden in (["get", "secrets"], ["delete", "pods"], ["list", "pods", "-n", "default"]):
        done = subprocess.run(
            ["kubectl", "-n", "ebb", "auth", "can-i", *forbidden, account],
            capture_output=True,
            text=True,
        )
        assert done.stdout.strip() == "no", forbidden


def crash(name: str) -> None:
    """Kill the program in this pod without a warning, the way running out of memory would."""
    (pod,) = [pod for pod in pods("gateway") if pod["metadata"]["name"] == name]
    (status,) = pod["status"]["containerStatuses"]
    container = status["containerID"].removeprefix("containerd://")
    find = f"crictl inspect --output go-template --template '{{{{.info.pid}}}}' {container}"
    command = ["docker", "exec", pod["spec"]["nodeName"], "sh", "-c", f"kill -9 $({find})"]
    subprocess.run(command, check=True)


def ready(pod: dict[str, Any]) -> bool:
    return all(status["ready"] for status in pod["status"]["containerStatuses"])


async def call_event(watcher: Watcher, *minutes: float) -> tuple[str, float]:
    """Ask for a cut below the power of the last 45 seconds."""
    now = time.time()
    usual = watcher.average(now - 45, now)
    limit = usual * (1 - CUT)
    print(f"usual {usual:.0f} W, limit {limit:.0f} W")
    levels = [f"{limit / 1e3:.3f}"] * len(minutes)
    desk = ("exec", "deploy/ebb-practice-grid", "--", "ebb", "grid", "call")
    name = kubectl(*desk, *levels, "--minutes", str(minutes[0])).strip()
    return name, limit


def check_power(watcher: Watcher, start: float, end: float, limit: float) -> None:
    watts = watcher.average(start, end)
    print(f"afterwards {watts:.0f} W")
    if watts > limit * 1.01:
        print([(round(at - start), round(watts)) for at, watts in watcher.watts])
    assert watts <= limit * 1.01


def reports() -> str:
    return kubectl("exec", "deploy/ebb-practice-grid", "--", "ebb", "grid", "reports")


def test_a_grid_event_during_which_a_server_dies(gateway: str) -> None:
    async def main() -> None:
        replay = Replay.parse((ROOT / "data/replays/azure-2024.ebbr").read_bytes())
        start = replay.common_start + round(14.5 * 3600)
        length = 90 + 2 * STEP + 30
        traffic = asyncio.create_task(play(gateway, replay, start, 0.04 * SERVERS, length))
        async with watching(gateway) as watcher:
            await asyncio.sleep(90)
            name, limit = await call_event(watcher, STEP / 60, STEP / 60)
            begins = time.time()
            await asyncio.sleep(STEP)
            assert watcher.seen[-1][1]["phase"] == "event"
            agents = " ".join(kubectl("logs", pod["metadata"]["name"]) for pod in pods("agent"))
            slept = max(
                sum(server["state"] == "asleep" for server in status["servers"])
                for _, status in watcher.seen
            )
            assert "GPU limits" in agents or slept > 0

            victim = pods("stand-in")[0]["metadata"]["name"]
            kubectl("delete", "pod", victim, "--grace-period=0", "--force")
            await asyncio.sleep(STEP + 15)
            check_power(watcher, begins + STEP, begins + 2 * STEP, limit)
            assert watcher.seen[-1][1]["phase"] != "event"
            assert len(watcher.seen[-1][1]["servers"]) == SERVERS  # Kubernetes sent a new one.
            assert all(s["state"] == "awake" for s in watcher.seen[-1][1]["servers"])

        answers = await traffic
        failed = [answer for answer in answers if answer.status != 200]
        print(f"{len(answers)} requests, {len(failed)} failed")
        # Only answers that the dead server had begun may be lost. It ran 40 at the very most.
        assert len(failed) <= 40
        assert len(answers) > 1000
        report = reports()
        assert f"practice-site during {name}" in report
        assert report.count("demand   MEAN") == 2

    asyncio.run(main())


def test_another_gateway_takes_over_during_a_grid_event() -> None:
    """The goal of stage 3: kill the copy that steers, and the promise is still kept."""
    leader = steering()
    names = [pod["metadata"]["name"] for pod in pods("gateway")]
    assert leader in names
    assert len(names) == 2
    other = next(name for name in names if name != leader)

    async def main(address: str) -> None:
        replay = Replay.parse((ROOT / "data/replays/azure-2024.ebbr").read_bytes())
        start = replay.common_start + round(14.5 * 3600)
        length = 90 + 2 * STEP + 30
        traffic = asyncio.create_task(play(address, replay, start, 0.04 * SERVERS, length))
        async with watching(address) as watcher:
            await asyncio.sleep(90)
            name, limit = await call_event(watcher, STEP / 30)
            begins = time.time()
            await asyncio.sleep(STEP)
            assert watcher.seen[-1][1]["phase"] == "event"
            assert watcher.seen[-1][1]["copies"]["leader"] == leader

            crash(leader)
            killed = time.time()
            while steering() != other:
                assert time.time() - killed < 20
                await asyncio.sleep(0.1)
            took = time.time() - killed
            print(f"another copy took over within {took:.1f} s")
            await asyncio.sleep(STEP + 15 - took)
            assert took < 5
            check_power(watcher, begins + STEP, begins + 2 * STEP, limit)
            assert watcher.seen[-1][1]["phase"] != "event"
            # Kubernetes has started it again, and now it follows.
            assert [ready(pod) for pod in pods("gateway")] == [True, True]
            assert steering() == other

        answers = await traffic
        failed = [answer for answer in answers if answer.status != 200]
        print(f"{len(answers)} requests, {len(failed)} failed")
        assert not failed
        assert len(answers) > 1000
        assert f"practice-site during {name}" in reports()

    with tunnel(f"pod/{other}") as address:
        asyncio.run(main(address))
