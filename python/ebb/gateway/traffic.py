"""Sends recorded traffic to a live, OpenAI-compatible server and times the answers.

The recordings hold only lengths, so the prompts are filler of the right length. Requests arrive as
they did in the recording, whether or not earlier ones have been answered.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass

import aiohttp

from ebb._engine import Playback, Priority, Replay

_TIERS = {Priority.URGENT: "priority", Priority.STANDARD: "default", Priority.FLEXIBLE: "flex"}


WAITING = -1  # The status of a request that nobody waited for any longer.


@dataclass(frozen=True)
class Answer:
    arrival: float  # Seconds from the start.
    priority: Priority
    tokens: int
    status: int  # 0 if the connection failed.
    first_token: float  # Seconds from arrival, or infinite.
    total: float


async def _send(
    session: aiohttp.ClientSession,
    url: str,
    model: str,
    arrival: float,
    prompt: int,
    tokens: int,
    priority: Priority,
    speed: float,
) -> Answer:
    body = {
        "model": model,
        "prompt": "tide" * prompt,
        "max_tokens": tokens,
        "ignore_eos": True,
        "stream": True,
        "service_tier": _TIERS[priority],
    }
    start = time.monotonic()
    first = float("inf")
    status = 0
    try:
        async with session.post(f"{url}/v1/completions", json=body) as reply:
            status = reply.status
            async for part in reply.content.iter_any():
                if b'"error":' in part:
                    status = 0  # It failed after the answer had begun.
                elif b"data:" in part:  # And not only a sign of life.
                    first = min(first, time.monotonic() - start)
    except aiohttp.ClientError:
        status = 0
    except asyncio.CancelledError:
        status = WAITING
    total = time.monotonic() - start
    return Answer(arrival, priority, tokens, status, first * speed, total * speed)


async def play(
    url: str,
    replay: Replay,
    start: int,
    scale: float,
    seconds: float,
    *,
    speed: float = 1.0,
    model: str = "any",
    until: Callable[[], bool] = lambda: False,
    patience: float | None = None,
) -> list[Answer]:
    """Replay ``seconds`` of traffic from Unix time ``start``, and wait for every answer.

    With ``patience``, wait only so many real seconds. The rest get the status ``WAITING``.
    """
    playback = Playback(replay, start, scale, 1)
    tasks: list[asyncio.Task[Answer]] = []
    began = time.monotonic()
    timeout = aiohttp.ClientTimeout(total=None)
    connector = aiohttp.TCPConnector(limit=0)
    async with aiohttp.ClientSession(timeout=timeout, connector=connector) as session:
        while (now := (time.monotonic() - began) * speed) < seconds and not until():
            requests = playback.take_until(now)
            for arrival, prompt, tokens, priority in zip(
                requests["arrival"],
                requests["context_tokens"],
                requests["generated_tokens"],
                requests["priority"],
                strict=True,
            ):
                request = _send(
                    session,
                    url,
                    model,
                    float(arrival),
                    max(1, int(prompt)),
                    max(1, int(tokens)),
                    Priority(int(priority)),
                    speed,
                )
                tasks.append(asyncio.create_task(request))
            await asyncio.sleep(0.01)
        if tasks and patience is not None:
            _, late = await asyncio.wait(tasks, timeout=patience)
            for task in late:
                task.cancel()
        return list(await asyncio.gather(*tasks))
