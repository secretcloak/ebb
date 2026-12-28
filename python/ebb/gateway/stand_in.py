"""Servers that look like vLLM from outside, with a simulated GPU inside.

Ebb's gateway needs AI servers to talk to, and most people have no spare rack of H100s. A stand-in
answers the same HTTP requests as vLLM, but its speed and power come from the simulator in the
engine. The text it writes is always the same. Everything else in the gateway is the real thing.

One process can play many servers: server 3 lives under ``/3``.
"""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import itertools
import json
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from ebb._engine import Hardware, Priority, Server, ServerState, ServingLimits

MODEL = "ebb/stand-in-70b"
_TICK = 0.025  # Real seconds between two looks at the simulated servers.
_FULL_CLOCK = 1980.0  # In MHz, as on an H100.
_TEXT = """No GPU was warmed up to write this . It comes from a stand-in server , which takes as
long and draws as much power as the simulator says a real one would ."""
_WORDS = _TEXT.split()


def words(count: int) -> str:
    """An answer of ``count`` tokens. Here, one word is one token."""
    return "".join(f"{word} " for word in itertools.islice(itertools.cycle(_WORDS), count))


def count_tokens(body: dict[str, Any]) -> int:
    """A rough guess at the length of a prompt: four characters to a token."""
    if "messages" in body:
        text = "".join(str(message.get("content") or "") for message in body["messages"])
    else:
        text = str(body.get("prompt", ""))
    return max(1, len(text) // 4)


class StandIn:
    """One simulated server. ``speed`` makes its time run faster than real time."""

    def __init__(self, hardware: Hardware | None = None, speed: float = 1.0) -> None:
        self._hardware = hardware or Hardware()
        self._server = Server(self._hardware, ServingLimits())
        self._speed = speed
        self._started = time.monotonic()
        self._last_arrival = 0.0
        self._answers: dict[float, asyncio.Queue[int]] = {}
        self._written: dict[float, int] = {}
        self.joules = 0.0
        self.broken = False

    def advance(self) -> None:
        """Bring the simulation up to the present and pass on new tokens."""
        if self.broken:
            return
        before = self._server.now
        now = max(before, (time.monotonic() - self._started) * self._speed)
        joules, finished = self._server.advance(now)
        self.joules += joules
        for arrival, tokens in self._server.progress():
            queue = self._answers.get(arrival)
            # Many small messages would keep this process busier than the thing it stands in for.
            if queue is not None and tokens - self._written.get(arrival, 0) >= 5:
                queue.put_nowait(tokens - self._written.get(arrival, 0))
                self._written[arrival] = tokens
        for arrival in finished:
            if (queue := self._answers.get(arrival)) is not None:
                queue.put_nowait(0)

    async def answer(self, prompt: int, tokens: int) -> AsyncIterator[int]:
        """Yield the number of new tokens each time there are some."""
        if self._server.state is ServerState.SLEEPING:
            raise HTTPException(503, "the server is asleep")
        self.advance()
        # The arrival time also serves as the name of a request, so no two may be the same.
        arrival = max(self._server.now, self._last_arrival + 1e-6)
        self._last_arrival = arrival
        queue = self._answers[arrival] = asyncio.Queue()
        self._server.submit(arrival, min(prompt, 65_535), tokens, Priority.URGENT)
        written = 0
        try:
            while (new := await queue.get()) > 0:
                written += new
                yield new
            if new < 0:
                raise ConnectionResetError("the server broke")
            if written < tokens:
                yield tokens - written
        finally:
            # A real server would stop here if nobody listens any more. This one finishes.
            del self._answers[arrival]
            self._written.pop(arrival, None)

    @property
    def asleep(self) -> bool:
        return self._server.state is ServerState.SLEEPING

    @property
    def clock(self) -> float:
        return self._server.clock

    def set_clock(self, share: float) -> None:
        self.advance()
        self._server.set_clock(share)

    def break_down(self) -> None:
        self.broken = True
        for queue in self._answers.values():
            queue.put_nowait(-1)

    def repair(self) -> None:
        """Start again, empty."""
        self.broken = False
        self._server = Server(self._hardware, ServingLimits())
        self._started = time.monotonic()
        self._last_arrival = 0.0

    @property
    def now(self) -> float:
        return self._server.now

    async def sleep(self) -> None:
        if not self._server.empty:
            raise HTTPException(409, "the server is busy")
        self._server.sleep_when_empty()
        while not self.asleep:
            await asyncio.sleep(_TICK)

    async def wake(self) -> None:
        self._server.wake()
        while self._server.state is not ServerState.AWAKE:
            await asyncio.sleep(_TICK)


def _event(data: dict[str, Any]) -> str:
    return f"data: {json.dumps(data, separators=(',', ':'))}\n\n"


async def _answer(stand_in: StandIn, body: dict[str, Any], chat: bool) -> Response:
    prompt = count_tokens(body)
    limit = body.get("max_completion_tokens") or body.get("max_tokens")
    tokens = min(int(limit or 200), 65_535)
    head = {
        "id": f"{'chatcmpl' if chat else 'cmpl'}-{time.monotonic_ns()}",
        "object": "chat.completion" if chat else "text_completion",
        "created": int(time.time()),
        "model": MODEL,
    }
    usage = {
        "prompt_tokens": prompt,
        "completion_tokens": tokens,
        "total_tokens": prompt + tokens,
    }
    pieces = stand_in.answer(prompt, tokens)
    if not body.get("stream"):
        async for _ in pieces:
            pass
        text = words(tokens)
        content = {"message": {"role": "assistant", "content": text}} if chat else {"text": text}
        choice = {"index": 0, "finish_reason": "length", **content}
        return JSONResponse({**head, "choices": [choice], "usage": usage})

    first = await anext(pieces)
    if chat:
        head["object"] = "chat.completion.chunk"
    with_usage = bool((body.get("stream_options") or {}).get("include_usage"))

    async def stream() -> AsyncIterator[str]:
        source = iter(itertools.cycle(_WORDS))

        def chunk(count: int, finish: str | None = None) -> str:
            text = "".join(f"{word} " for word in itertools.islice(source, count))
            piece = {"delta": {"content": text}} if chat else {"text": text}
            return _event({**head, "choices": [{"index": 0, "finish_reason": finish, **piece}]})

        yield chunk(first)
        async for count in pieces:
            yield chunk(count)
        yield chunk(0, "length")
        if with_usage:
            yield _event({**head, "choices": [], "usage": usage})
        yield "data: [DONE]\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")


def _routes(stand_in: StandIn) -> APIRouter:
    router = APIRouter()

    def working() -> None:
        if stand_in.broken:
            raise HTTPException(503, "the server is broken")

    # What vLLM offers.
    @router.get("/health")
    async def health() -> None:
        working()

    @router.get("/v1/models")
    async def models() -> dict[str, Any]:
        working()
        return {"object": "list", "data": [{"id": MODEL, "object": "model", "owned_by": "ebb"}]}

    @router.post("/v1/chat/completions")
    async def chat(request: Request) -> Response:
        working()
        return await _answer(stand_in, await request.json(), chat=True)

    @router.post("/v1/completions")
    async def completions(request: Request) -> Response:
        working()
        return await _answer(stand_in, await request.json(), chat=False)

    @router.post("/sleep")
    async def sleep(level: int = 1) -> None:
        working()
        await stand_in.sleep()

    @router.post("/wake_up")
    async def wake() -> None:
        working()
        await stand_in.wake()

    @router.get("/is_sleeping")
    async def is_sleeping() -> dict[str, bool]:
        working()
        return {"is_sleeping": stand_in.asleep}

    # What Ebb's agent on a machine offers.
    @router.get("/agent/power")
    async def power() -> dict[str, float]:
        working()
        stand_in.advance()
        return {"seconds": stand_in.now, "joules": stand_in.joules, "clock": stand_in.clock}

    @router.post("/agent/clock")
    async def clock(request: Request) -> None:
        working()
        stand_in.set_clock(float((await request.json())["share"]))

    # For drills.
    @router.post("/break")
    async def break_it() -> None:
        stand_in.break_down()

    @router.post("/repair")
    async def repair() -> None:
        stand_in.repair()

    return router


class FakeGpus:
    """Shows a stand-in's energy to `agent/fake-nvml`, and obeys the clock that is set there.

    That way Ebb's own agent can measure and slow a stand-in, as it would a machine with GPUs. The
    GPUs share the energy of the whole server equally.
    """

    def __init__(self, stand_in: StandIn, folder: Path) -> None:
        self._stand_in = stand_in
        self._folder = folder
        self._gpus = Hardware().gpus
        self._counted = 0  # Of this stand-in's energy, in millijoules for each GPU.
        folder.mkdir(parents=True, exist_ok=True)

    def advance(self) -> None:
        used = round(self._stand_in.joules * 1e3 / self._gpus)
        # The counters live as long as the machine and only ever rise. When a server is replaced,
        # the old one and the new one may both run for a moment, so they take turns to add.
        with (self._folder / "lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            for number in range(self._gpus):
                counter = self._folder / f"gpu{number}.energy"
                before = 0
                with contextlib.suppress(OSError, ValueError):
                    before = int(counter.read_text())
                new = self._folder / f"gpu{number}.energy.new"
                new.write_text(f"{before + used - self._counted}\n")
                new.replace(counter)
        self._counted = used
        # All GPUs work on every answer, so the slowest one sets the pace.
        megahertz = [_FULL_CLOCK]
        for number in range(self._gpus):
            with contextlib.suppress(OSError, ValueError):
                megahertz.append(float((self._folder / f"gpu{number}.clock").read_text()))
        share = min(megahertz) / _FULL_CLOCK
        if abs(share - self._stand_in.clock) > 0.005:
            self._stand_in.set_clock(share)


def create_app(
    count: int, speed: float = 1.0, prefix: str = "/{number}", gpus: Path | None = None
) -> FastAPI:
    """An app that plays ``count`` servers, under ``/0``, ``/1`` and so on.

    ``gpus`` is a folder through which `agent/fake-nvml` can see the GPUs of the first server.
    """
    servers = [StandIn(speed=speed) for _ in range(count)]
    shown = None if gpus is None else FakeGpus(servers[0], gpus)

    async def tick() -> None:
        while True:
            for server in servers:
                server.advance()
            if shown is not None:
                shown.advance()
            await asyncio.sleep(_TICK)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        ticking = asyncio.create_task(tick())
        yield
        ticking.cancel()

    app = FastAPI(title="Ebb stand-in servers", lifespan=lifespan)
    app.state.servers = servers
    for number, server in enumerate(servers):
        app.include_router(_routes(server), prefix=prefix.format(number=number))
    return app
