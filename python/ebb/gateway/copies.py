"""Several copies of the gateway. All answer requests, one of them steers, any may take over.

The copy that steers sends the others its orders about once a second: what each AI server is for,
how much held work may start, and everything it remembers. They answer with what they are doing,
and promise not to take over for a while. So each of them can carry on at any moment, and a dead
copy costs only the answers that it was passing on itself. See `claim.py` for the rules.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import math
import secrets
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import aiohttp

from ebb._engine import Duty, Settings, Totals
from ebb.gateway.claim import Claim
from ebb.gateway.cluster import Kubernetes, Lease, Pods, Record, Taken, address_of
from ebb.gateway.config import Config
from ebb.gateway.control import Operator
from ebb.gateway.grid_link import GridLink
from ebb.gateway.servers import Alone, LiveFleet, LiveServer, Load, State

log = logging.getLogger("ebb.gateway")

_FAILURES = (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError, KeyError, TypeError)
_SETTINGS = (
    "pooled",
    "urgent_servers",
    "standard_servers",
    "flexible_servers",
    "urgent_clock",
    "standard_clock",
    "flexible_clock",
    "draining_clock",
    "sleeping_servers",
    "flexible_per_second",
)
# What a silent copy was last known to do is believed for this many times the length of the lease.
_BELIEVED = 10


def callback_token(key: str) -> str:
    """The same at every copy, so that a push message may arrive at any of them."""
    return hmac.new(key.encode(), b"openadr callback", hashlib.sha256).hexdigest()


@dataclass(frozen=True)
class Report:
    """What another copy is doing."""

    version: int  # The newest duties that it follows.
    held: int
    loads: dict[str, Load]
    log_begins: float
    at: float


def _numbers(totals: Sequence[Totals]) -> list[list[int]]:
    return [[t.requests, t.prompt_tokens, t.finished, t.finished_answer_tokens] for t in totals]


class _Tally:
    """Adds up the work of all copies, also of those that are gone."""

    def __init__(self) -> None:
        self.sum = _numbers([Totals()] * 3)
        self.seen: dict[str, list[list[int]]] = {}

    def add(self, who: str, totals: list[list[int]]) -> None:
        last = self.seen.get(who, _numbers([Totals()] * 3))
        for whole, now, before in zip(self.sum, totals, last, strict=True):
            for i in range(4):
                whole[i] += max(0, now[i] - before[i])
        self.seen[who] = totals


class Copies(Alone):
    def __init__(
        self,
        config: Config,
        fleet: LiveFleet,
        operator: Operator,
        grid: GridLink | None,
        session: aiohttp.ClientSession,
    ) -> None:
        assert config.cluster is not None
        cluster = config.cluster
        self.name = cluster.name
        self.takeovers = 0
        self._claim = Claim(cluster.lease_seconds)
        self._seconds = cluster.lease_seconds
        self._port = cluster.copy_port
        self._fleet = fleet
        self._operator = operator
        self._grid = grid
        self._session = session
        self._headers = {"Authorization": f"Bearer {config.copies_key}"}
        kubernetes = Kubernetes(cluster, session)
        self._lease = Lease(kubernetes, cluster)
        self._pods = Pods(kubernetes, cluster.agent_namespace, cluster.copies, self._look_around)
        self._record: Record | None = None
        self._works = True  # Kubernetes, as far as we know.
        self._ready = False  # Whether this copy has looked at the servers since it took over.
        self._addresses: dict[str, str] = {}  # Of the others.
        self._known_since: dict[str, float] = {}
        self._staying: set[str] = set()  # Those of them that are not about to stop.
        self._informers: dict[str, asyncio.Task[None]] = {}
        self._bells: dict[str, asyncio.Event] = {}
        self._reports: dict[str, Report] = {}
        self._held_elsewhere = 0  # What the copy that steers said last.
        self._tally = _Tally()
        self._life = secrets.token_hex(4)  # A pod may start its container again.
        self._leader: str | None = None
        self._heard = -math.inf
        self._led_since = -math.inf
        self._retiring = False
        self._retired = asyncio.Event()

    # What the rest of the gateway wants to know.

    @property
    def term(self) -> int:  # type: ignore[override]
        return self._claim.term

    @property
    def leading(self) -> bool:  # type: ignore[override]
        return self._claim.leading and self._ready

    @property
    def out_of_touch(self) -> bool:  # type: ignore[override]
        return not self.leading and time.monotonic() - self._heard > self._seconds

    @property
    def informed(self) -> bool:  # type: ignore[override]
        return self.leading or self._heard > -math.inf

    def may_steer(self) -> bool:
        return self._ready and self._claim.may_steer(time.monotonic(), self._staying)

    def all_clear(self, server: LiveServer) -> bool:
        now = time.monotonic()
        for name in self._addresses:
            report = self._reports.get(name)
            if report is None:
                since = max(self._led_since, self._known_since[name])
                if now - since < _BELIEVED * self._seconds:
                    return False
            elif now - report.at < _BELIEVED * self._seconds and (
                report.version < self._fleet.version or server.url in report.loads
            ):
                return False
        return True

    def totals(self, own: Sequence[Totals]) -> list[Totals]:
        self._tally.add(f"{self.name} {self._life}", _numbers(own))
        return [Totals(*numbers) for numbers in self._tally.sum]

    def held(self, own: int) -> int:
        if self.leading:
            return own + sum(report.held for report in self._reports.values())
        return own + self._held_elsewhere

    def tell(self) -> None:
        for bell in self._bells.values():
            bell.set()

    @property
    def leader_url(self) -> str | None:
        """Where to find the copy that steers, if that is another one."""
        if self.leading or self.out_of_touch or self._leader is None:
            return None
        return self._addresses.get(self._leader)

    def status(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "leads": self.leading,
            "leader": self.name if self.leading else self._leader,
            "term": self.term,
            "others": sorted(self._addresses),
        }

    # Who is there?

    def _look_around(self) -> None:
        pods = (self._pods.found or {}).values()
        found = {pod["metadata"]["name"]: pod for pod in pods}
        found.pop(self.name, None)
        self._staying = {n for n, p in found.items() if "deletionTimestamp" not in p["metadata"]}
        addresses = {name: address_of(pod, self._port) for name, pod in found.items()}
        wanted = {name: url for name, url in addresses.items() if url is not None}
        self._staying &= set(wanted)
        for name in [n for n, url in self._addresses.items() if wanted.get(n) != url]:
            self._informers.pop(name).cancel()
            del self._bells[name], self._known_since[name]
            self._reports.pop(name, None)
        for name in set(wanted) - set(self._informers):
            self._bells[name] = asyncio.Event()
            self._known_since[name] = time.monotonic()
            self._informers[name] = asyncio.ensure_future(self._keep_informed(name, wanted[name]))
        self._addresses = wanted
        self._share_loads()

    # Steering.

    async def _keep_informed(self, name: str, url: str) -> None:
        """Send another copy its orders, or ask it who steers if this copy does not."""
        bell = self._bells[name]
        while True:
            bell.clear()
            pause = self._seconds / 3
            if self.leading:
                try:
                    await self._inform(name, url)
                except _FAILURES as error:
                    log.debug("the copy %s does not answer: %r", name, error)
            elif not self._claim.leading:
                answer = await self._ask(name, url)
                pause = self._seconds / (30 if answer == "silent" else 12)
            try:
                await asyncio.wait_for(bell.wait(), pause)
            except asyncio.TimeoutError:
                continue
            await asyncio.sleep(0.02)  # Changes often come together.

    async def _ask(self, name: str, url: str) -> str:
        """Ask another copy whether it knows of one that steers. The answer is "free" if not.

        This goes on all the time. A copy that steers without the record, because Kubernetes does
        not answer it, may be frozen. It has to be silent for long before another one takes over.
        """
        asked = time.monotonic()
        try:
            async with self._session.get(
                f"{url}/ebb/copies/bound",
                headers=self._headers,
                timeout=aiohttp.ClientTimeout(total=self._seconds / 6),
            ) as reply:
                reply.raise_for_status()
                bound = bool((await reply.json())["bound"])
        except _FAILURES:
            self._claim.unanswered(name, asked, time.monotonic())
            return "silent"
        self._claim.answered(name)
        return "bound" if bound else "free"

    async def _inform(self, name: str, url: str) -> None:
        asked = time.monotonic()
        async with self._session.post(
            f"{url}/ebb/copies/orders",
            json=self._orders(name),
            headers=self._headers,
            timeout=aiohttp.ClientTimeout(total=self._seconds / 3),
        ) as reply:
            reply.raise_for_status()
            found = await reply.json()
        if not found["promised"]:
            if found["term"] > self._claim.term:
                self._step_down(found["term"])
            return
        if not self._claim.leading:
            return
        self._claim.trust(name, asked)
        self._reports[name] = Report(
            found["version"],
            found["held"],
            {url: Load(*load) for url, load in found["loads"].items()},
            found["log_begins"],
            asked,
        )
        self._tally.add(found["life"], found["totals"])
        self._share_loads()

    def _share_loads(self) -> None:
        if not self.leading:
            return
        for server in self._fleet.servers:
            loads = [r.loads[server.url] for r in self._reports.values() if server.url in r.loads]
            server.elsewhere = sum(loads, Load())
            if server.duty.sleeps:
                server.look()  # Perhaps it may go to sleep now.
        self._fleet.share = self._share(self._fleet.held)

    def _share(self, held: int) -> float:
        whole = self.held(self._fleet.held)
        return held / whole if whole else 1 / (1 + len(self._reports))

    def _orders(self, name: str) -> dict[str, Any]:
        """Everything that this copy has to know, whether it goes on following or takes over."""
        fleet = self._fleet
        report = self._reports.get(name)
        its_loads = {} if report is None else report.loads
        its_held = 0 if report is None else report.held
        loads = {
            server.url: (
                whole.requests - its.requests,
                whole.unread - its.unread,
            )
            for server in fleet.servers
            if (whole := server.own_load + server.elsewhere).requests
            and (its := its_loads.get(server.url, Load())) is not None
        }
        self.totals(fleet.totals)
        orders: dict[str, Any] = {
            "leader": self.name,
            "term": self._claim.term,
            "version": fleet.version,
            "settings": [getattr(fleet.settings, name) for name in _SETTINGS],
            "duties": {
                server.url: [list(server.duty.takes), server.duty.clock, server.duty.sleeps]
                for server in fleet.servers
            },
            "states": {server.url: server.state.value for server in fleet.servers},
            "loads": loads,
            "share": self._share(its_held),
            "held_elsewhere": self.held(fleet.held) - its_held,
            "tally": [self._tally.sum, self._tally.seen],
            "operator": self._operator.memory(),
            "grid": None if self._grid is None else self._grid.memory(),
        }
        if self._grid is not None and (oldest := self._grid.oldest) is not None:
            log_of_site = self._operator.log
            if report is not None and report.log_begins > max(oldest, log_of_site.begins) + 1:
                orders["history"] = log_of_site.since(oldest)
        return orders

    # Following.

    def receive(self, orders: dict[str, Any]) -> dict[str, Any]:
        """Do what the copy says that steers, and tell it what this one is doing."""
        now = time.monotonic()
        led = self._claim.leading
        if not self._claim.promise(orders["term"], now):
            return {"promised": False, "term": self._claim.term}
        if led:
            self._step_down(orders["term"])
        if self._leader != orders["leader"]:
            log.info("%s steers now", orders["leader"])
        self._leader = orders["leader"]
        self._heard = now
        try:
            self._learn(orders)
        except _FAILURES as error:
            log.warning("the orders of %s were not understood: %r", self._leader, error)
        begins = self._operator.log.begins
        return {
            "promised": True,
            "version": self._fleet.version,
            "life": f"{self.name} {self._life}",
            "totals": _numbers(self._fleet.totals),
            "held": self._fleet.held,
            "loads": {
                server.url: (server.own_load.requests, server.own_load.unread)
                for server in self._fleet.servers
                if server.jobs
            },
            "log_begins": begins if begins < math.inf else time.time(),
        }

    def _learn(self, orders: dict[str, Any]) -> None:
        settings = Settings()
        for name, value in zip(_SETTINGS, orders["settings"], strict=True):
            setattr(settings, name, value)
        fleet = self._fleet
        fleet.obey(
            settings,
            {url: Duty(*duty) for url, duty in orders["duties"].items()},
            {url: State(state) for url, state in orders["states"].items()},
            {url: Load(*load) for url, load in orders["loads"].items()},
        )
        fleet.version = orders["version"]
        fleet.share = orders["share"]
        self._held_elsewhere = orders["held_elsewhere"]
        self._tally.sum, self._tally.seen = orders["tally"]
        self._operator.recall(orders["operator"])
        if self._grid is not None and orders["grid"] is not None:
            self._grid.recall(orders["grid"])
        if (history := orders.get("history")) is not None:
            self._operator.log.prepend(history)

    # Who steers?

    async def run(self) -> None:
        looking = asyncio.ensure_future(self._pods.run())
        try:
            while not self._retiring:
                started = time.monotonic()
                try:
                    await self._turn()
                    if not self._works:
                        log.info("Kubernetes answers again")
                    self._works = True
                except _FAILURES as error:
                    if self._works:
                        log.warning("Kubernetes does not say who steers: %r", error)
                    self._works = False
                await asyncio.sleep(max(0.05, started + self._seconds / 6 - time.monotonic()))
            await self._resign()
        finally:
            looking.cancel()
            for task in self._informers.values():
                task.cancel()
            self._retired.set()

    async def _turn(self) -> None:
        """Renew the right to steer, or look whether it is free."""
        asked = time.monotonic()
        if self._claim.leading and not self._claim.still_leads(asked):
            self._step_down(self._claim.term)
        if self._claim.leading:
            assert self._record is not None
            try:
                self._record = await self._lease.write(self._record, self.name, self._claim.term)
                self._claim.renew(asked)
            except Taken:
                record = await self._lease.read()
                if (record.holder, record.term) == (self.name, self._claim.term):
                    self._record = record  # The answer to an earlier attempt got lost.
                else:
                    self._step_down(record.term)
            return
        self._record = record = await self._lease.read()
        self._claim.see(record.version, time.monotonic())
        if record.holder and not await self._nobody_steers():
            return
        term = max(record.term, self._claim.term) + 1
        asked = time.monotonic()
        try:
            self._record = await self._lease.write(record, self.name, term)
            won = self._claim.win(term, asked, time.monotonic())
        except Taken:
            return
        if won:
            await self._take_over(record.holder)

    async def _nobody_steers(self) -> bool:
        """Whether the record has lapsed, and no other copy knows better or may be frozen."""
        if self._pods.found is None:
            return False  # There may be copies that this one has not heard of.
        silent = [name for name in self._addresses if self._claim.is_silent(name)]
        if not self._claim.may_take(time.monotonic(), silent):
            return False
        asks = [self._ask(name, url) for name, url in self._addresses.items() if name not in silent]
        return all([reply == "free" for reply in await asyncio.gather(*asks)])

    async def _take_over(self, before: str) -> None:
        # The last orders may be a second old, so look at every server first.
        looks = [asyncio.ensure_future(s.check(sleeping=True)) for s in self._fleet.servers]
        if looks:
            _, late = await asyncio.wait(looks, timeout=self._seconds / 6)
            for look in late:
                look.cancel()
            await asyncio.gather(*looks, return_exceptions=True)
        self._reports.clear()
        self._led_since = time.monotonic()
        self._ready = True
        self.takeovers += 1
        log.info(
            "steering from now on, as number %d%s",
            self._claim.term,
            f", in place of {before}" if before else "",
        )
        self._share_loads()
        self._fleet.changed()
        self.tell()
        if self._grid is not None:
            self._grid.look_now()

    def overruled(self) -> None:
        if self.leading:
            self._step_down(self._claim.term)

    def _step_down(self, term: int) -> None:
        self._claim.lose(term)
        self._ready = False
        log.warning("another copy steers now")

    # Leaving.

    def retire(self) -> None:
        """Let another copy take over at once, because this one is about to stop."""
        self._retiring = True

    async def _resign(self) -> None:
        if not self._claim.leading or self._record is None:
            return
        self._claim.lose()
        self._ready = False
        try:
            await self._lease.write(self._record, "", self._claim.term)
            log.info("stopped steering")
        except (*_FAILURES, Taken) as error:
            log.warning("could not hand over: %r", error)

    async def retired(self) -> None:
        self.retire()
        await self._retired.wait()

    def bound(self) -> bool:
        return self._claim.bound(time.monotonic())
