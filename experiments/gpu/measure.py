"""Measures the power and speed of a real GPU that serves an AI model, to test the simulator.

    python measure.py workload.json.gz --server "vllm serve MODEL ..." --model MODEL

Runs on the rented machine, inside a vLLM container, with nothing from Ebb installed. It prints what
it finds as numbered lines of compressed text, so that the job's log is the only thing to copy back.
``compare.py`` reads that log.

The phases, in order: the empty GPU, the loaded model at rest, a steady number of requests at a
time, reading long prompts, the same at slower clocks if the machine allows it, recorded traffic,
putting the server to sleep and waking it, and a restart.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import gzip
import json
import random
import shlex
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Awaitable
from pathlib import Path
from typing import Any

import aiohttp
import pynvml

URL = "http://127.0.0.1:8000"
STEADY = (1, 2, 4, 8, 16, 32, 64, 96, 128, 192)
CLOCK_SHARES = (0.75, 0.57, 0.4)
SECONDS = 60
VOCABULARY = 100_000  # Prompts are random tokens below this, so nothing can be cached.


class Recorder(threading.Thread):
    """Notes power, energy, clock and temperature five times a second."""

    def __init__(self) -> None:
        super().__init__(daemon=True)
        pynvml.nvmlInit()
        self.gpus = [
            pynvml.nvmlDeviceGetHandleByIndex(i) for i in range(pynvml.nvmlDeviceGetCount())
        ]
        self.samples: list[list[float]] = []
        self.stop = threading.Event()

    def run(self) -> None:
        while not self.stop.wait(0.2):
            self.samples.append(
                [
                    round(time.time(), 2),
                    sum(pynvml.nvmlDeviceGetPowerUsage(g) for g in self.gpus),
                    sum(pynvml.nvmlDeviceGetTotalEnergyConsumption(g) for g in self.gpus),
                    pynvml.nvmlDeviceGetClockInfo(self.gpus[0], pynvml.NVML_CLOCK_SM),
                    pynvml.nvmlDeviceGetTemperature(self.gpus[0], pynvml.NVML_TEMPERATURE_GPU),
                ]
            )


class Bench:
    def __init__(self, model: str, scale: float) -> None:
        self.model = model
        self.scale = scale  # Shortens every phase, for a dry run.
        self.phases: list[dict[str, Any]] = []
        self.requests: list[list[float]] = []
        self.running: list[list[float]] = []
        self.random = random.Random(1)
        self.session: aiohttp.ClientSession

    async def phase(self, name: str, work: Awaitable[Any], **about: float) -> None:
        """Times the work. A phase that fails is noted, and the others still run."""
        start = time.time()
        try:
            await work
        except (aiohttp.ClientError, RuntimeError) as error:
            print(f"{name} failed: {error!r}", flush=True)
            name = f"{name}, failed"
        self.phases.append({"name": name, "start": start, "end": time.time(), **about})
        print(f"{name} {about}: {time.time() - start:.0f} s", flush=True)

    async def request(self, prompt: int, answer: int, kind: int = 0) -> None:
        body = {
            "model": self.model,
            "prompt": [self.random.randrange(1000, VOCABULARY) for _ in range(max(1, prompt))],
            "max_tokens": max(1, answer),
            "ignore_eos": True,
            "temperature": 0,
            "stream": True,
        }
        sent, first = time.time(), 0.0
        async with self.session.post(f"{URL}/v1/completions", json=body) as reply:
            reply.raise_for_status()
            async for line in reply.content:
                if not first and line.startswith(b"data:"):
                    first = time.time()
        self.requests.append(
            [round(t, 3) for t in (sent, first, time.time())] + [prompt, answer, kind]
        )

    async def steady(self, at_once: int, prompt: int, answer: int) -> None:
        """Keeps ``at_once`` requests in progress, by starting one whenever one ends."""
        end = time.time() + SECONDS * self.scale

        async def worker() -> None:
            while time.time() < end:
                # Different lengths, so that the requests do not move in step.
                await self.request(prompt, round(answer * self.random.uniform(0.5, 1.5)))

        workers = [asyncio.create_task(worker()) for _ in range(at_once)]
        await asyncio.sleep(max(0, end - time.time()))
        for task in workers:
            task.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
        await asyncio.sleep(3 * self.scale)

    async def play(self, workload: list[list[float]]) -> None:
        """Sends requests at their recorded times, without waiting for earlier ones."""
        start = time.time()
        tasks = []
        for at, prompt, answer, kind in workload:
            if at > workload[-1][0] * self.scale:
                break
            await asyncio.sleep(max(0, start + at - time.time()))
            tasks.append(asyncio.create_task(self.request(int(prompt), int(answer), int(kind))))
        await asyncio.gather(*tasks)

    async def command(self, path: str) -> None:
        async with self.session.post(f"{URL}/{path}") as reply:
            reply.raise_for_status()

    async def watch(self) -> None:
        """Notes how many requests the server is working on, and how many wait."""
        while True:
            now = time.time()
            try:
                async with self.session.get(f"{URL}/metrics") as reply:
                    text = await reply.text()
                counts = [
                    sum(
                        float(line.rsplit(" ", 1)[1])
                        for line in text.splitlines()
                        if line.startswith(f"vllm:num_requests_{what}{{")
                    )
                    for what in ("running", "waiting")
                ]
                self.running.append([round(now, 2), *counts])
            except aiohttp.ClientError:
                pass  # The server is starting or gone.
            await asyncio.sleep(1)


def set_clock(megahertz: int | None) -> bool:
    """Only the machine's owner may set clocks. Many clouds do not pass that right on."""
    command = (
        ["nvidia-smi", "-rgc"] if megahertz is None else ["nvidia-smi", "-lgc", str(megahertz)]
    )
    try:
        result = subprocess.run(command, capture_output=True, text=True)
    except FileNotFoundError:
        return False
    if result.returncode:
        print(f"{shlex.join(command)}: {result.stdout.strip()} {result.stderr.strip()}", flush=True)
    return result.returncode == 0


async def start(command: str, session: aiohttp.ClientSession) -> subprocess.Popen[bytes]:
    server = subprocess.Popen(
        shlex.split(command), stdout=sys.stderr, stderr=sys.stderr, start_new_session=True
    )
    while True:
        if server.poll() is not None:
            raise RuntimeError(f"the server ended with code {server.returncode}")
        try:
            async with session.get(f"{URL}/health") as reply:
                if reply.status == 200:
                    return server
        except aiohttp.ClientError:
            pass
        await asyncio.sleep(0.5)


def end(server: subprocess.Popen[bytes]) -> None:
    server.send_signal(signal.SIGINT)
    try:
        server.wait(60)
    except subprocess.TimeoutExpired:
        server.kill()
        server.wait()


def show(result: dict[str, Any]) -> None:
    text = base64.b64encode(gzip.compress(json.dumps(result).encode(), 9)).decode()
    lines = [text[i : i + 2000] for i in range(0, len(text), 2000)]
    for i, line in enumerate(lines):
        print(f"EBB {i + 1}/{len(lines)} {line}", flush=True)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workload", type=Path)
    parser.add_argument("--server", required=True, help="the command that starts the server")
    parser.add_argument("--model", required=True)
    parser.add_argument(
        "--scale", type=float, default=1.0, help="shorten the phases, for a dry run"
    )
    args = parser.parse_args()
    workload = json.loads(gzip.decompress(args.workload.read_bytes()))

    recorder = Recorder()
    recorder.start()
    gpu = recorder.gpus[0]
    top_clock = pynvml.nvmlDeviceGetMaxClockInfo(gpu, pynvml.NVML_CLOCK_SM)
    about = {
        "gpu": pynvml.nvmlDeviceGetName(gpu),
        "gpus": len(recorder.gpus),
        "driver": pynvml.nvmlSystemGetDriverVersion(),
        "power_limit": pynvml.nvmlDeviceGetEnforcedPowerLimit(gpu),
        "top_clock": top_clock,
        "server": args.server,
    }
    print(json.dumps(about), flush=True)

    bench = Bench(args.model, args.scale)
    rest = SECONDS * args.scale
    timeout = aiohttp.ClientTimeout(total=None)
    connector = aiohttp.TCPConnector(limit=0)
    async with aiohttp.ClientSession(timeout=timeout, connector=connector) as session:
        bench.session = session
        await bench.phase("empty", asyncio.sleep(rest))

        async def boot() -> None:
            nonlocal server
            server = await start(args.server, session)

        server: subprocess.Popen[bytes]
        await bench.phase("first start", boot())
        watcher = asyncio.create_task(bench.watch())
        try:
            await bench.phase("warm up", bench.steady(8, 500, 200))
            await bench.phase("loaded", asyncio.sleep(rest))
            for at_once in STEADY:
                await bench.phase("answering", bench.steady(at_once, 500, 500), at_once=at_once)
            for at_once in (1, 8):
                await bench.phase("reading", bench.steady(at_once, 4000, 1), at_once=at_once)
            for share in CLOCK_SHARES:
                if not set_clock(round(top_clock * share)):
                    break
                for at_once in (8, 64, 128):
                    steady = bench.steady(at_once, 500, 500)
                    await bench.phase("answering", steady, at_once=at_once, clock=share)
            set_clock(None)
            for name, requests in workload.items():
                await bench.phase(name, bench.play(requests))
            await bench.phase("going to sleep", bench.command("sleep?level=1"))
            await bench.phase("asleep", asyncio.sleep(rest))
            await bench.phase("waking", bench.command("wake_up"))
            await bench.phase("first answer", bench.request(500, 1))
            end(server)
            await bench.phase("stopped", asyncio.sleep(rest / 2))
            await bench.phase("restart", boot())
        finally:
            watcher.cancel()
            set_clock(None)
            if server.poll() is None:
                end(server)
            recorder.stop.set()
            show(
                {
                    "about": about,
                    "phases": bench.phases,
                    "samples": recorder.samples,
                    "running": bench.running,
                    "requests": bench.requests,
                }
            )


if __name__ == "__main__":
    asyncio.run(main())
