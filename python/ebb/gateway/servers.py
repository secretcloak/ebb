"""The AI servers behind the gateway: which are up, what each is for, and where a request goes."""

from __future__ import annotations

import asyncio
import contextlib
import enum
import logging
import random
import time
from collections import deque
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass, field
from typing import Any

import aiohttp

from ebb._engine import Duty, Hardware, Priority, Settings, Totals, duties, fit
from ebb.gateway.config import Config, ServerConfig

log = logging.getLogger("ebb.gateway")

_FAILURES = (aiohttp.ClientError, asyncio.TimeoutError)
_CHECK_SECONDS = 2.0
_GIVE_UP = 30.0  # Seconds without a server before a request fails.
_ASK = aiohttp.ClientTimeout(total=2)
_SLEEP = aiohttp.ClientTimeout(total=120)
# Unread prompt tokens hold up a server about as much as one more running request per this many.
_TOKENS_PER_REQUEST = 250


class State(enum.Enum):
    AWAKE = "awake"
    FALLING_ASLEEP = "falling asleep"
    ASLEEP = "asleep"
    WAKING = "waking"
    BROKEN = "broken"


class NoServer(Exception):
    """No server can take the request at the moment."""


@dataclass(eq=False)
class Job:
    """One request on its way through the gateway."""

    priority: Priority
    prompt_tokens: int
    arrival: float = field(default_factory=time.monotonic)
    first_token: float | None = None
    server: LiveServer | None = None
    released: bool = False  # It has been held, or never had to be.


class LiveServer:
    """One AI server that speaks vLLM's protocol, with Ebb's agent next to it."""

    def __init__(self, config: ServerConfig, session: aiohttp.ClientSession) -> None:
        self.url = config.url
        self.agent = config.agent
        self.state = State.BROKEN  # Until it answers.
        self.duty: Duty = duties(Settings(), [False])[0]
        self.clock = 1.0
        self.jobs: set[Job] = set()
        self._session = session
        self._can_sleep = True
        self._failures = 0
        self._look = asyncio.Event()
        self._last_energy: tuple[float, float] | None = None

    @property
    def load(self) -> float:
        unread = sum(job.prompt_tokens for job in self.jobs if job.first_token is None)
        return len(self.jobs) + unread / _TOKENS_PER_REQUEST

    @property
    def resting(self) -> bool:
        return self.duty.sleeps or self.state in (State.FALLING_ASLEEP, State.ASLEEP)

    def follow(self, duty: Duty) -> None:
        self.duty = duty
        self._look.set()

    def leave(self, job: Job) -> None:
        self.jobs.discard(job)
        job.server = None
        if not self.jobs:
            self._look.set()

    def lost(self) -> None:
        """A request found this server gone."""
        self._failures = 2
        self._look.set()

    async def _get(self, url: str) -> Any:
        async with self._session.get(url, timeout=_ASK) as response:
            response.raise_for_status()
            return await response.json()

    async def _post(self, url: str, timeout: aiohttp.ClientTimeout, body: Any = None) -> None:
        async with self._session.post(url, json=body, timeout=timeout) as response:
            response.raise_for_status()

    async def _check(self) -> None:
        async with self._session.get(f"{self.url}/health", timeout=_ASK) as response:
            response.raise_for_status()
        self._failures = 0
        if self.state is State.BROKEN:
            try:
                asleep = (await self._get(f"{self.url}/is_sleeping"))["is_sleeping"]
                self._can_sleep = True
            except aiohttp.ClientResponseError:
                asleep = self._can_sleep = False
            self.clock = 1.0 if self.agent is None else float("nan")
            self._last_energy = None
            self.state = State.ASLEEP if asleep else State.AWAKE

    async def _obey(self, changed: Callable[[], None]) -> None:
        if self.agent and self.clock != self.duty.clock:
            clock = self.duty.clock
            await self._post(f"{self.agent}/clock", _ASK, {"share": clock})
            self.clock = clock
        if self.duty.sleeps and self.state is State.AWAKE and not self.jobs and self._can_sleep:
            self.state = State.FALLING_ASLEEP
            await self._post(f"{self.url}/sleep?level=1", _SLEEP)
            self.state = State.ASLEEP
            changed()
        if not self.duty.sleeps and self.state is State.ASLEEP:
            self.state = State.WAKING
            await self._post(f"{self.url}/wake_up", _SLEEP)
            self.state = State.AWAKE
            changed()

    async def run(self, changed: Callable[[], None]) -> None:
        """Keep checking on the server, and carry out its duty."""
        next_check = 0.0
        while True:
            self._look.clear()
            before = self.state
            try:
                if self._failures or time.monotonic() >= next_check:
                    await self._check()
                    next_check = time.monotonic() + _CHECK_SECONDS * random.uniform(0.9, 1.1)
                if self.state is not State.BROKEN:
                    await self._obey(changed)
            except _FAILURES as error:
                self._failures += 1
                if self._failures >= 2 and self.state is not State.BROKEN:
                    log.warning("%s is down: %s", self.url, error or type(error).__name__)
                    self.state = State.BROKEN
                elif self.state in (State.FALLING_ASLEEP, State.WAKING):
                    self.state = State.BROKEN  # Nobody knows, so look again.
                next_check = time.monotonic() + _CHECK_SECONDS / 2
            if (self.state is State.BROKEN) != (before is State.BROKEN):
                changed()
            wait = next_check - time.monotonic()
            if self._failures and self.state is not State.BROKEN:
                wait = 0.1
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._look.wait(), max(0.01, wait))

    async def read_watts(self) -> float | None:
        """Average power since the last reading, or None if it is unknown."""
        if self.agent is None or self.state is State.BROKEN:
            return None
        try:
            reading = await self._get(f"{self.agent}/power")
        except _FAILURES:
            return None
        now, last = (float(reading["seconds"]), float(reading["joules"])), self._last_energy
        self._last_energy = now
        if last is None or now[0] <= last[0] or now[1] < last[1]:
            return None
        return (now[1] - last[1]) / (now[0] - last[0])

    def estimate_watts(self, hardware: Hardware) -> float:
        """Power as the simulator sees it, for a server without a meter."""
        if self.state is State.BROKEN:
            return 0.0
        if self.state is State.ASLEEP:
            return hardware.sleeping_watts
        if not self.jobs:
            return hardware.idle_watts
        clock = self.clock if self.clock == self.clock else 1.0
        return hardware.answering_watts(len(self.jobs), clock)


class LiveFleet:
    """All servers together. It follows the same settings as a simulated fleet."""

    def __init__(self, config: Config, session: aiohttp.ClientSession) -> None:
        self.servers = [LiveServer(server, session) for server in config.servers]
        self.settings = Settings()
        self.totals = [Totals(), Totals(), Totals()]
        self.hardware = Hardware()
        self._held: deque[asyncio.Future[None]] = deque()
        self._credit = 0.0
        self._changed = asyncio.Event()

    @property
    def working(self) -> list[LiveServer]:
        return [server for server in self.servers if server.state is not State.BROKEN]

    @property
    def held(self) -> int:
        return len(self._held)

    @property
    def asleep(self) -> int:
        return sum(server.state is State.ASLEEP for server in self.servers)

    def tasks(self) -> list[Awaitable[None]]:
        return [server.run(self._servers_changed) for server in self.servers]

    def _servers_changed(self) -> None:
        self.apply(self.settings)

    def apply(self, settings: Settings) -> None:
        self.settings = settings
        working = self.working
        shared = fit(settings, len(working))
        for server, duty in zip(
            working, duties(shared, [server.resting for server in working]), strict=True
        ):
            server.follow(duty)
        changed, self._changed = self._changed, asyncio.Event()
        changed.set()

    def release(self, seconds: float) -> None:
        """Let held requests go, as many as the settings allow in this time."""
        per_second = self.settings.flexible_per_second
        self._credit = self._credit + per_second * seconds if per_second >= 0 else len(self._held)
        while self._credit >= 1 and self._held:
            waiting = self._held.popleft()
            if not waiting.done():
                waiting.set_result(None)
                self._credit -= 1
        if not self._held:
            self._credit = 0.0

    async def _hold(self) -> None:
        waiting: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._held.append(waiting)
        try:
            await waiting
        finally:
            if waiting in self._held:
                self._held.remove(waiting)

    def arrive(self, job: Job) -> None:
        total = self.totals[job.priority.value]
        total.requests += 1
        total.prompt_tokens += job.prompt_tokens

    def finish(self, job: Job, answer_tokens: int) -> None:
        total = self.totals[job.priority.value]
        total.finished += 1
        total.finished_answer_tokens += answer_tokens

    async def place(self, job: Job, avoid: Collection[LiveServer] = ()) -> LiveServer:
        """Wait until the request may start, and give it to the least busy server of its pool."""
        if not job.released:
            if job.priority is Priority.FLEXIBLE and self.settings.flexible_per_second >= 0:
                await self._hold()
            job.released = True
        give_up = time.monotonic() + _GIVE_UP
        while True:
            awake = [s for s in self.servers if s.state is State.AWAKE and s not in avoid]
            pool = [s for s in awake if s.duty.takes[job.priority.value]]
            if not pool and job.priority is not Priority.FLEXIBLE:
                pool = awake  # Its own pool is still waking up, and someone is waiting.
            if pool:
                server = min(pool, key=lambda s: (s.load, random.random()))
                server.jobs.add(job)
                job.server = server
                return server
            try:
                left = give_up - time.monotonic()
                await asyncio.wait_for(self._changed.wait(), max(0.0, left))
            except asyncio.TimeoutError:
                raise NoServer from None
