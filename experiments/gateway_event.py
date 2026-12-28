"""Run the gateway in real time on recorded traffic, with and without a grid event.

Two identical sets of stand-in servers get the same requests at the same moment, each through a
gateway of its own. One gateway is told to cut power. The other carries on, which shows what would
have happened.

    python experiments/gateway_event.py data/replays/azure-2024.ebbr build/gateway-event

takes a little over an hour and writes power.csv, answers.csv and summary.json.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import csv
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import aiohttp
import numpy as np
from ebb._engine import Priority, Replay
from ebb.gateway.traffic import Answer, play

KEY = "experiment"
NAMES = ("ebb", "without")


def start(folder: Path, servers: int) -> list[subprocess.Popen[bytes]]:
    """Two sets of stand-ins on ports 9000 and 9001, with gateways on 8080 and 8081."""
    environment = {**os.environ, "EBB_OPERATOR_KEY": KEY}
    processes = []
    for i, name in enumerate(NAMES):
        for command in (
            ["stand-ins", "--port", str(9000 + i)],
            ["gateway", "--stand-ins", f"http://127.0.0.1:{9000 + i}", "--port", str(8080 + i)],
        ):
            log = (folder / f"{name}-{command[0]}.log").open("wb")
            line = [sys.executable, "-m", "ebb.cli", *command, "--servers", str(servers)]
            processes.append(subprocess.Popen(line, env=environment, stdout=log, stderr=log))
    return processes


async def operate(session: aiohttp.ClientSession, port: int, body: Any = None) -> dict[str, Any]:
    url = f"http://127.0.0.1:{port}/ebb/{'status' if body is None else 'event'}"
    method = "GET" if body is None else "POST"
    async with session.request(method, url, json=body) as reply:
        reply.raise_for_status()
        found: dict[str, Any] = await reply.json()
        return found


async def watch(session: aiohttp.ClientSession, began: float, rows: list[list[Any]]) -> None:
    while True:
        await asyncio.sleep(1 - (time.monotonic() - began) % 1)
        ebb, without = await asyncio.gather(operate(session, 8080), operate(session, 8081))
        states = [server["state"] for server in ebb["servers"]]
        rows.append(
            [
                round(time.monotonic() - began),
                ebb["phase"],
                ebb["target_watts"],
                ebb["watts"],
                without["watts"],
                ebb["held_requests"],
                states.count("asleep"),
                sum(bool(server["takes"]) for server in ebb["servers"]),
            ]
        )


async def run(args: argparse.Namespace) -> tuple[list[list[Any]], list[list[Answer]], float]:
    replay = Replay.parse(args.replay.read_bytes())
    begin = replay.common_start + round(args.hour * 3600)
    seconds = (args.before + args.minutes + args.after) * 60
    headers = {"Authorization": f"Bearer {KEY}"}
    rows: list[list[Any]] = []
    async with aiohttp.ClientSession(headers=headers) as session:
        for port in (8080, 8081):
            while True:
                with contextlib.suppress(aiohttp.ClientError):
                    async with session.get(f"http://127.0.0.1:{port}/healthz") as reply:
                        if reply.status == 200:
                            break
                await asyncio.sleep(0.2)
        began = time.monotonic()
        watching = asyncio.create_task(watch(session, began, rows))
        scale = args.servers / 25
        playing = [
            asyncio.create_task(play(f"http://127.0.0.1:{port}", replay, begin, scale, seconds))
            for port in (8080, 8081)
        ]
        await asyncio.sleep(args.before * 60)
        event = {"cut": args.cut, "minutes": args.minutes}
        status = await operate(session, 8080, event)
        answers = [await task for task in playing]
        watching.cancel()
    return rows, answers, float(status["target_watts"])


def slowest(answers: list[Answer], field: str, quantile: float) -> float:
    return float(np.quantile([getattr(a, field) for a in answers], quantile))


def summarize(
    args: argparse.Namespace, rows: list[list[Any]], answers: list[list[Answer]], target: float
) -> dict[str, Any]:
    seconds = np.array([row[0] for row in rows])
    watts = np.array([row[3] for row in rows], dtype=float)
    twin = np.array([row[4] for row in rows], dtype=float)
    event = np.array([row[1] == "event" for row in rows])
    first = int(seconds[event][0])
    during = watts[event]
    minutes = np.convolve(during, np.ones(60) / 60, "valid")
    fives = np.convolve(during[60:], np.ones(300) / 300, "valid")
    reached = np.flatnonzero(during <= target)
    back = [row[0] for row in rows if row[1] == "normal" and row[0] > first]
    after = watts[seconds > first + args.minutes * 60]
    summary: dict[str, Any] = {
        "servers": args.servers,
        "cut": args.cut,
        "minutes": args.minutes,
        "target_kw": round(target / 1e3, 2),
        "seconds_to_target": int(reached[0]) + 1 if len(reached) else None,
        "average_kw": round(during[60:].mean() / 1e3, 2),
        "highest_five_minutes_kw": round(fives.max() / 1e3, 2),
        "highest_minute_kw": round(minutes[60:].max() / 1e3, 2),
        "without_ebb_kw": round(twin[event].mean() / 1e3, 2),
        "highest_minute_before_kw": round(
            np.convolve(watts[~event & (seconds < first)][10:], np.ones(60) / 60, "valid").max()
            / 1e3,
            2,
        ),
        "highest_minute_after_kw": round(
            np.convolve(after, np.ones(60) / 60, "valid").max() / 1e3, 2
        ),
        "most_held": max(row[5] for row in rows),
        "most_asleep": max(row[6] for row in rows),
        "seconds_to_catch_up": back[0] - first - args.minutes * 60 if back else None,
        "requests": len(answers[0]),
        "failed": {
            name: sum(a.status != 200 for a in found)
            for name, found in zip(NAMES, answers, strict=True)
        },
    }
    for priority in Priority:
        entry = {}
        for name, found in zip(NAMES, answers, strict=True):
            ours = [
                a
                for a in found
                if a.priority is priority
                and a.status == 200
                and first <= a.arrival < first + args.minutes * 60
            ]
            entry[name] = {
                "requests": len(ours),
                "median_first_token": round(slowest(ours, "first_token", 0.5), 3),
                "slowest_1%_first_token": round(slowest(ours, "first_token", 0.99), 3),
                "median": round(slowest(ours, "total", 0.5), 2),
                "slowest_1%": round(slowest(ours, "total", 0.99), 2),
            }
        summary[priority.name.lower()] = entry
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("replay", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--servers", type=int, default=16)
    parser.add_argument("--cut", type=float, default=0.2)
    parser.add_argument("--hour", type=float, default=14.0)
    parser.add_argument("--before", type=float, default=5, help="minutes")
    parser.add_argument("--minutes", type=float, default=30)
    parser.add_argument("--after", type=float, default=30, help="minutes")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    processes = start(args.output, args.servers)
    try:
        rows, answers, target = asyncio.run(run(args))
    finally:
        for process in processes:
            process.terminate()
        for process in processes:
            process.wait()
    with (args.output / "power.csv").open("w", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        names = "second,phase,target_watts,watts,watts_without_ebb,held,asleep,serving"
        writer.writerow(names.split(","))
        writer.writerows(rows)
    with (args.output / "answers.csv").open("w", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(["run", "arrival", "priority", "tokens", "status", "first_token", "total"])
        for name, found in zip(NAMES, answers, strict=True):
            for a in found:
                times = (f"{a.first_token:.3f}", f"{a.total:.3f}")
                label = a.priority.name.lower()
                writer.writerow([name, f"{a.arrival:.2f}", label, a.tokens, a.status, *times])
    summary = summarize(args, rows, answers, target)
    (args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
