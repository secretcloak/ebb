"""The AI servers behind the gateway: which are up, what each is for, and where a request goes."""

from __future__ import annotations

import asyncio
import contextlib
import enum
import logging
import math
import random
import time
from collections import deque
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import aiohttp

from ebb._engine import Duty, Hardware, Priority, Settings, Totals, duties, fit
from ebb.gateway.battery import LiveBattery
from ebb.gateway.building import LiveBuilding
from ebb.gateway.config import Config
from ebb.gateway.machines import Agent
from ebb.gateway.training_jobs import TrainingJobs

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
    LEAVING = "leaving"  # It finishes its work and gets no more. It will not come back.
    BROKEN = "broken"


_USELESS = (State.LEAVING, State.BROKEN)


@dataclass(frozen=True)
class Load:
    """What one server is doing."""

    requests: int = 0
    unread: int = 0  # Prompt tokens that it has not read yet.

    def __add__(self, other: Load) -> Load:
        return Load(self.requests + other.requests, self.unread + other.unread)


class Alone:
    """The other copies of the gateway, and which of them steers, for a gateway that has none."""

    term = 0
    leading = True  # Only the copy that leads may steer.
    out_of_touch = False  # Whether no copy that leads has been heard from lately.
    informed = True  # Whether this copy has ever known what each server is for.

    def may_steer(self) -> bool:
        return True

    def all_clear(self, server: LiveServer) -> bool:
        """Whether no other copy uses this server, and none will before it is told that it may."""
        return True

    def totals(self, own: Sequence[Totals]) -> list[Totals]:
        """All work that has arrived, at any copy."""
        return list(own)

    def held(self, own: int) -> int:
        return own

    def tell(self) -> None:
        """Something has changed that other copies should know at once."""

    def overruled(self) -> None:
        """An agent takes orders from another copy, which has taken over later."""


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
    """One AI server that speaks vLLM's protocol."""

    def __init__(self, url: str, session: aiohttp.ClientSession) -> None:
        self.url = url
        self.agent: Agent | None = None  # On the machine where the server runs.
        self.state = State.BROKEN  # Until it answers.
        self.duty: Duty = duties(Settings(), [False])[0]
        self.jobs: set[Job] = set()
        self.elsewhere = Load()  # From other copies of the gateway.
        self._session = session
        self._can_sleep = True
        self._failures = 0
        self._look = asyncio.Event()

    @property
    def own_load(self) -> Load:
        unread = sum(job.prompt_tokens for job in self.jobs if job.first_token is None)
        return Load(len(self.jobs), unread)

    @property
    def load(self) -> float:
        whole = self.own_load + self.elsewhere
        return whole.requests + whole.unread / _TOKENS_PER_REQUEST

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

    def look(self) -> None:
        """Something has changed that may matter for what this server should do."""
        self._look.set()

    def lost(self) -> None:
        """A request found this server gone."""
        self._failures = 2
        self._look.set()

    async def _get(self, url: str) -> Any:
        async with self._session.get(url, timeout=_ASK) as response:
            response.raise_for_status()
            return await response.json()

    async def _post(self, url: str, timeout: aiohttp.ClientTimeout) -> None:
        async with self._session.post(url, timeout=timeout) as response:
            response.raise_for_status()

    async def check(self, sleeping: bool = False) -> None:
        """Ask the server whether it is well, and also whether it sleeps if nobody knows."""
        async with self._session.get(f"{self.url}/health", timeout=_ASK) as response:
            response.raise_for_status()
        self._failures = 0
        if self.state is State.BROKEN or sleeping:
            try:
                asleep = (await self._get(f"{self.url}/is_sleeping"))["is_sleeping"]
                self._can_sleep = True
            except aiohttp.ClientResponseError:
                asleep = self._can_sleep = False
            self.state = State.ASLEEP if asleep else State.AWAKE

    async def _obey(self, fleet: LiveFleet) -> None:
        others = fleet.others
        if self.agent is not None and others.may_steer():
            term = others.term
            if not await self.agent.obey(term) and term == others.term:
                others.overruled()
        if not others.may_steer():
            return
        idle = not self.jobs and others.all_clear(self)
        if self.duty.sleeps and self.state is State.AWAKE and idle and self._can_sleep:
            self.state = State.FALLING_ASLEEP
            await self._post(f"{self.url}/sleep?level=1", _SLEEP)
            self.state = State.ASLEEP
            fleet.changed()
        if not self.duty.sleeps and self.state is State.ASLEEP:
            self.state = State.WAKING
            await self._post(f"{self.url}/wake_up", _SLEEP)
            self.state = State.AWAKE
            fleet.changed()

    async def run(self, fleet: LiveFleet) -> None:
        """Keep checking on the server, and carry out its duty."""
        next_check = 0.0
        while True:
            self._look.clear()
            before = self.state
            try:
                if self._failures or time.monotonic() >= next_check:
                    await self.check(sleeping=fleet.others.out_of_touch)
                    next_check = time.monotonic() + _CHECK_SECONDS * random.uniform(0.9, 1.1)
                if self.state is not State.BROKEN:
                    await self._obey(fleet)
            except _FAILURES as error:
                self._failures += 1
                if self._failures >= 2 and self.state is not State.BROKEN:
                    log.warning("%s is down: %s", self.url, error or type(error).__name__)
                    self.state = State.BROKEN
                elif self.state in (State.FALLING_ASLEEP, State.WAKING):
                    self.state = State.BROKEN  # Nobody knows, so look again.
                next_check = time.monotonic() + _CHECK_SECONDS / 2
            if (self.state is State.BROKEN) != (before is State.BROKEN):
                fleet.changed()
            wait = next_check - time.monotonic()
            if self._failures and self.state is not State.BROKEN:
                wait = 0.1
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._look.wait(), max(0.01, wait))

    def estimate_watts(self, hardware: Hardware) -> float:
        """Power as the simulator sees it, for a server without a meter."""
        if self.state is State.BROKEN:
            return 0.0
        if self.state is State.ASLEEP:
            return hardware.sleeping_watts
        requests = len(self.jobs) + self.elsewhere.requests
        if requests == 0:
            return hardware.idle_watts
        clock = 1.0 if self.agent is None or math.isnan(self.agent.clock) else self.agent.clock
        return hardware.answering_watts(requests, clock)


def _same_duty(one: Duty, other: Duty) -> bool:
    return (one.takes, one.clock, one.sleeps) == (other.takes, other.clock, other.sleeps)


class LiveFleet:
    """All servers together. It follows the same settings as a simulated fleet."""

    def __init__(self, config: Config, session: aiohttp.ClientSession) -> None:
        self.servers: list[LiveServer] = []
        self.agents: list[Agent] = []  # One for each machine, also for those without a server.
        self.training = TrainingJobs(config, session)
        self.building = LiveBuilding(config.building) if config.building else None
        self.battery = LiveBattery(config.battery) if config.battery else None
        self.agents += self.training.agents
        self.settings = Settings()
        self.totals = [Totals(), Totals(), Totals()]
        self.hardware = Hardware()
        self.others = Alone()
        self.version = 0  # Of the duties. It grows when they change.
        self.share = 1.0  # The part of all held requests that this copy may let go.
        self._held: deque[asyncio.Future[None]] = deque()
        self._credit = 0.0
        self._news = asyncio.Event()
        self._running: dict[LiveServer, asyncio.Task[None]] = {}
        self._started = False
        for entry in config.servers:
            server = LiveServer(entry.url, session)
            if entry.agent is not None:
                agent = Agent(entry.agent, session, config.agent_key)
                self.agents.append(agent)
                self.settle(server, agent)
            self.add(server)

    # Servers come and go.

    @staticmethod
    def settle(server: LiveServer, agent: Agent | None) -> None:
        """Say on which machine a server runs."""
        if server.agent is not None:
            server.agent.servers.discard(server)
        server.agent = agent
        if agent is not None:
            agent.servers.add(server)

    def add(self, server: LiveServer) -> None:
        self.servers.append(server)
        if self._started:
            self._running[server] = asyncio.ensure_future(server.run(self))

    def dismiss(self, server: LiveServer) -> None:
        """Send this server no more requests. It may finish what it has begun."""
        if server.state is not State.LEAVING:
            server.state = State.LEAVING
            self._stop(server)
            self.changed()

    def remove(self, server: LiveServer) -> None:
        self.dismiss(server)
        self.settle(server, None)
        self.servers.remove(server)

    def _stop(self, server: LiveServer) -> None:
        if (task := self._running.pop(server, None)) is not None:
            task.cancel()

    def start(self) -> None:
        self._started = True
        for server in self.servers:
            self._running[server] = asyncio.ensure_future(server.run(self))

    async def stop(self) -> None:
        tasks = list(self._running.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    @property
    def working(self) -> list[LiveServer]:
        return [server for server in self.servers if server.state not in _USELESS]

    async def read_watts(self) -> tuple[float, int]:
        """Average power since the last call, and how many servers it had to be estimated for.

        Machines that train are read too, but not counted.
        """
        await asyncio.gather(*(agent.read() for agent in self.agents))
        apart = set(self.training.agents)
        watts = sum(a.watts for a in self.agents if a.watts is not None and a not in apart)
        blind = [s for s in self.servers if s.agent is None or s.agent.watts is None]
        return watts + sum(s.estimate_watts(self.hardware) for s in blind), len(blind)

    @property
    def held(self) -> int:
        return len(self._held)

    @property
    def asleep(self) -> int:
        return sum(server.state is State.ASLEEP for server in self.servers)

    def changed(self) -> None:
        """A server came, went, fell asleep or woke up."""
        if self.others.leading:
            self.apply(self.settings)
        else:
            self._wake_waiting()

    def _wake_waiting(self) -> None:
        news, self._news = self._news, asyncio.Event()
        news.set()

    def apply(self, settings: Settings) -> None:
        """Run the servers like this from now on. Only for the copy that leads."""
        self.settings = settings
        working = self.working
        shared = fit(settings, len(working))
        new = False
        for server, duty in zip(
            working, duties(shared, [server.resting for server in working]), strict=True
        ):
            new = new or not _same_duty(duty, server.duty)
            server.follow(duty)
        if new:
            self.version += 1
        self._wake_waiting()
        self.others.tell()

    def obey(
        self,
        settings: Settings,
        duties: Mapping[str, Duty],
        states: Mapping[str, State],
        loads: Mapping[str, Load],
    ) -> None:
        """Do as the copy says that leads."""
        self.settings = settings
        for server in self.servers:
            if (duty := duties.get(server.url)) is not None:
                server.duty = duty
            state = states.get(server.url)
            if state not in (None, *_USELESS) and server.state not in _USELESS:
                server.state = state
            server.elsewhere = loads.get(server.url, Load())
        self._wake_waiting()

    def release(self, seconds: float) -> None:
        """Let held requests go, as many as the settings allow in this time."""
        per_second = self.settings.flexible_per_second
        if per_second >= 0:
            self._credit += per_second * self.share * seconds
        else:
            self._credit = len(self._held)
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
                # Its own pool is still waking up, and someone is waiting.
                pool = [s for s in awake if self.others.leading or not s.duty.sleeps]
            if pool:
                server = min(pool, key=lambda s: (s.load, random.random()))
                server.jobs.add(job)
                job.server = server
                return server
            try:
                left = give_up - time.monotonic()
                await asyncio.wait_for(self._news.wait(), max(0.0, left))
            except asyncio.TimeoutError:
                raise NoServer from None
