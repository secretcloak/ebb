"""Break things in the middle of a grid event, one at a time, and measure what happens.

    python experiments/drills.py data/replays/azure-2024.ebbr build/drills
    python experiments/drills.py data/replays/azure-2024.ebbr build/drills --only meters-stuck

Each drill has a site of its own: 16 simulated servers with an agent each, two copies of Ebb,
a small Kubernetes and a grid operator. The programs of the gateway are the real ones, in processes
that can be killed. Requests reach them through a balancer that tries the next copy if one does not
accept a connection, as a Service in Kubernetes would.

Power is read from the simulated GPUs themselves and not from what Ebb believes. Three drills run at
a time, about ten minutes each.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import csv
import itertools
import json
import subprocess
import sys
import tempfile
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any

import aiohttp
import numpy as np
from ebb._engine import Priority, Replay
from ebb.gateway import grid_operator
from ebb.gateway.grid_desk import Desk
from ebb.gateway.traffic import WAITING, Answer, play

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from gateway_rig import serving  # noqa: E402
from site_rig import Site, site  # noqa: E402

SERVERS = 16
CUT = 0.2
BEFORE, EVENT, AFTER = 180, 360, 60  # Seconds.
PATIENCE = 30  # So long after the last request, some held ones may still wait.
FAULT = 120  # Seconds into the event.


class Drill:
    def __init__(self, s: Site, operator: Any, replay: Replay, url: str) -> None:
        self.site = s
        self.operator = operator  # The program of the grid operator.
        self.replay = replay
        self.url = url
        self.extra: list[asyncio.Task[list[Answer]]] = []


async def nothing(d: Drill) -> None:
    """Nothing breaks"""


async def servers_die(d: Drill) -> None:
    """4 of 16 servers die"""
    for stand_in in list(d.site.machines.all.values())[:4]:
        stand_in.break_down()


async def meters_silent(d: Drill) -> None:
    """All power meters fall silent"""
    for agent in d.site.machines.agents.values():
        agent.state.meter = "silent"


async def meters_stuck(d: Drill) -> None:
    """4 of 16 meters are stuck, and show no use"""
    for agent in list(d.site.machines.agents.values())[:4]:
        agent.state.meter = "stuck"


async def traffic_doubles(d: Drill) -> None:
    """Twice as many requests arrive"""
    begin = d.replay.common_start + round(14.5 * 3600)
    seconds = EVENT - FAULT + AFTER
    d.extra.append(
        asyncio.create_task(play(d.url, d.replay, begin, SERVERS / 25, seconds, patience=PATIENCE))
    )


async def leader_dies(d: Drill) -> None:
    """The gateway that steers is killed"""
    leader = await d.site.leader()
    assert leader is not None
    assert leader.process is not None
    leader.process.kill()
    leader.process.wait()
    await asyncio.sleep(5)
    d.site.run(leader)


async def all_copies_die(d: Drill) -> None:
    """All gateways are killed"""
    for copy in d.site.copies.values():
        assert copy.process is not None
        copy.process.kill()
        copy.process.wait()
    await asyncio.sleep(5)
    for copy in d.site.copies.values():
        d.site.run(copy)


async def kubernetes_down(d: Drill) -> None:
    """Kubernetes does not answer any more"""
    d.site.api.down = True


async def grid_silent(d: Drill) -> None:
    """The grid operator cannot be reached"""
    d.operator.silent = True


DRILLS: dict[str, Callable[[Drill], Awaitable[None]]] = {
    function.__name__.replace("_", "-"): function
    for function in (
        nothing,
        servers_die,
        meters_silent,
        meters_stuck,
        traffic_doubles,
        leader_dies,
        all_copies_die,
        kubernetes_down,
        grid_silent,
    )
}


class Silence:
    """Passes requests on, or drops them."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self.silent = False

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if self.silent and scope["type"] == "http":
            raise ConnectionResetError
        await self.app(scope, receive, send)


@contextlib.asynccontextmanager
async def balancer(s: Site) -> AsyncIterator[str]:
    """Gives each new connection to the next copy that accepts it."""
    turns = itertools.count()

    async def carry(source: asyncio.StreamReader, sink: asyncio.StreamWriter) -> None:
        with contextlib.suppress(OSError):
            while data := await source.read(65_536):
                sink.write(data)
                await sink.drain()
        sink.close()

    async def accept(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        first = next(turns)
        copies = list(s.copies.values())
        for i in range(len(copies)):
            address = copies[(first + i) % len(copies)].url.removeprefix("http://").split(":")
            with contextlib.suppress(OSError):
                there = await asyncio.open_connection(address[0], int(address[1]))
                await asyncio.gather(carry(reader, there[1]), carry(there[0], writer))
                return
        writer.close()

    server = await asyncio.start_server(accept, "127.0.0.1", 0, backlog=1000)
    async with server:
        yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"


async def measure(s: Site, began: float, rows: list[tuple[float, float]]) -> None:
    """The power that the servers really draw, once a second."""
    last, before = time.monotonic(), 0.0
    for stand_in in s.machines.all.values():
        stand_in.advance()
        before += stand_in.joules
    while True:
        await asyncio.sleep(1 - (time.monotonic() - began) % 1)
        joules = 0.0
        for stand_in in s.machines.all.values():
            stand_in.advance()
            joules += stand_in.joules
        now = time.monotonic()
        rows.append((now - began, (joules - before) / (now - last)))
        last, before = now, joules


def average(rows: list[tuple[float, float]], begin: float, end: float) -> float:
    return float(np.mean([watts for at, watts in rows if begin <= at < end]))


async def run(name: str, args: argparse.Namespace) -> dict[str, Any]:
    replay = Replay.parse(args.replay.read_bytes())
    app = grid_operator.create_app("staff", "site-secret")
    operator = Silence(app)
    rows: list[tuple[float, float]] = []
    log = (args.output / f"{name}.log").open("wb")
    with tempfile.TemporaryDirectory() as folder:
        async with serving(operator) as grid_url:
            grid = {
                "url": grid_url,
                "client_id": grid_operator.SITE,
                "client_secret": "site-secret",
                "site": "drill",
                "poll_seconds": 2,
            }
            async with (
                site(Path(folder), 2, SERVERS, grid, log) as s,
                balancer(s) as url,
                aiohttp.ClientSession() as http,
            ):
                drill = Drill(s, operator, replay, url)
                desk = Desk(http, grid_url)
                await desk.sign_in(grid_operator.STAFF, "staff")
                began = time.monotonic()
                measuring = asyncio.create_task(measure(s, began, rows))
                begin = replay.common_start + 14 * 3600
                seconds = BEFORE + EVENT + AFTER
                playing = asyncio.create_task(
                    play(url, replay, begin, SERVERS / 25, seconds, patience=PATIENCE)
                )
                await asyncio.sleep(BEFORE)
                usual = average(rows, BEFORE - 120, BEFORE)
                limit = usual * (1 - CUT)
                await desk.ask([limit / 1e3], EVENT, time.time())
                called = time.monotonic() - began
                await asyncio.sleep(FAULT)
                await DRILLS[name](drill)
                answers = await playing
                for more in drill.extra:
                    answers += await more
                measuring.cancel()
                reports = len(app.state.store["reports"])
    return summarize(name, rows, answers, usual, limit, called, reports, args.output)


def summarize(
    name: str,
    rows: list[tuple[float, float]],
    answers: list[Answer],
    usual: float,
    limit: float,
    called: float,
    reports: int,
    output: Path,
) -> dict[str, Any]:
    with (output / f"{name}.csv").open("w", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(["second", "watts", "limit_watts"])
        for at, watts in rows:
            during = called <= at < called + EVENT
            writer.writerow([round(at), round(watts), round(limit) if during else ""])
    reached = next(at - called for at, watts in rows if at > called and watts <= limit)
    fault = called + FAULT
    after = np.array([watts for at, watts in rows if fault <= at < called + EVENT])
    halves = np.convolve(after, np.ones(30) / 30, "valid")
    over = np.flatnonzero(halves > limit * 1.01)
    urgent = [
        a for a in answers if a.priority is Priority.URGENT and fault <= a.arrival < called + EVENT
    ]
    good = [a.total for a in urgent if a.status == 200]
    whole = average(rows, called + 60, called + EVENT)
    return {
        "drill": name,
        "what": (DRILLS[name].__doc__ or "").strip(),
        "usual_kw": round(usual / 1e3, 2),
        "limit_kw": round(limit / 1e3, 2),
        "average_kw": round(whole / 1e3, 2),
        "after_the_fault_kw": round(float(after.mean()) / 1e3, 2),
        "highest_half_minute_after_the_fault_kw": round(float(halves.max()) / 1e3, 2),
        "seconds_until_back_below_the_limit": int(over[-1]) + 1 if len(over) else 0,
        "seconds_to_target": round(reached, 1),
        "kept": whole <= limit,
        "requests": len(answers),
        "failed": sum(a.status not in (200, WAITING) for a in answers),
        "still_held_at_the_end": sum(a.status == WAITING for a in answers),
        "urgent_median": round(float(np.median(good)), 2),
        "urgent_slowest_1%": round(float(np.quantile(good, 0.99)), 2),
        "reports": reports,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("replay", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--only", choices=DRILLS)
    parser.add_argument("--at-once", type=int, default=3)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.only:
        summary = asyncio.run(run(args.only, args))
        (args.output / f"{args.only}.json").write_text(json.dumps(summary, indent=2) + "\n")
        print(json.dumps(summary, indent=2))
        return
    waiting = list(DRILLS)
    running: list[subprocess.Popen[bytes]] = []
    failures = 0
    while waiting or running:
        while waiting and len(running) < args.at_once:
            command = [sys.executable, __file__, str(args.replay), str(args.output)]
            running.append(subprocess.Popen([*command, "--only", waiting.pop(0)]))
        time.sleep(1)
        done = [process for process in running if process.poll() is not None]
        failures += sum(process.returncode != 0 for process in done)
        running = [process for process in running if process not in done]
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
