"""Measures the live fleet once a second and lets the controller steer it."""

from __future__ import annotations

import asyncio
import itertools
import logging
import math
import time
from collections import deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from ebb._engine import (
    BatterySeen,
    BuildingPower,
    ControllerConfig,
    FleetConfig,
    Observation,
    Phase,
    SiteConfig,
    SiteController,
    SiteControllerConfig,
    TrainingOrder,
)
from ebb.gateway.config import Config
from ebb.gateway.servers import LiveFleet

log = logging.getLogger("ebb.gateway")

_BASELINE_SECONDS = 60


_LOG_SECONDS = 26 * 3600  # Long enough to report on an event that lasts a day.


class PowerLog:
    """What the site drew lately, in Unix time."""

    def __init__(self, seconds: float = _LOG_SECONDS) -> None:
        self._keep = seconds
        self._entries: deque[tuple[float, float, float]] = deque()  # Start, end, watts.

    def add(self, end: float, seconds: float, watts: float) -> None:
        self._entries.append((end - seconds, end, watts))
        while self._entries[0][1] < end - self._keep:
            self._entries.popleft()

    @property
    def begins(self) -> float:
        return self._entries[0][0] if self._entries else math.inf

    def since(self, start: float) -> list[tuple[float, float, float]]:
        """All readings after this moment."""
        found = itertools.takewhile(lambda entry: entry[1] > start, reversed(self._entries))
        return [*found][::-1]

    def prepend(self, older: Iterable[Sequence[float]]) -> None:
        """Add what another copy measured before this one started."""
        begins = self.begins
        found = [(e[0], e[1], e[2]) for e in older if e[0] < begins]
        if found and found[-1][1] > begins:
            found[-1] = (found[-1][0], begins, found[-1][2])
        self._entries.extendleft(reversed(found))

    def between(self, start: float, end: float) -> PowerSummary | None:
        """Power between two moments, or None if there is no reading."""
        covered = joules = peak = 0.0
        for begin, until, watts in reversed(self._entries):
            if until <= start:
                break
            if (overlap := min(until, end) - max(begin, start)) > 0:
                covered += overlap
                joules += overlap * watts
                peak = max(peak, watts)
        if covered <= 0:
            return None
        return PowerSummary(joules / covered, peak, covered / (end - start))


@dataclass(frozen=True)
class PowerSummary:
    mean: float
    peak: float
    covered: float  # The share of the time for which there are readings.


class NotReady(Exception):
    """There is no recent power to compare with yet."""


class Operator:
    def __init__(self, config: Config, fleet: LiveFleet) -> None:
        self._fleet = fleet
        self.speed = config.speed
        self._period = ControllerConfig().period_seconds
        simulated = FleetConfig()
        simulated.servers = max(2, len(fleet.servers))  # It adapts when there are more or fewer.
        training = [job.simulated() for job in fleet.training.all]
        building = fleet.building.simulated() if fleet.building else None
        battery = fleet.battery.simulated() if fleet.battery else None
        site = SiteConfig(simulated, training, building, battery)
        settings = SiteControllerConfig()
        settings.plan_ahead = config.plan_ahead and bool(training or building or battery)
        limits = settings.serving.limits
        limits.urgent_agreed = config.agreed_slowdown.urgent
        limits.standard_agreed = config.agreed_slowdown.standard
        limits.flexible_agreed = config.agreed_slowdown.flexible
        settings.plan_in_background = True  # Requests must not wait for it.
        self._controller = SiteController(settings, site)
        self._passing_on: asyncio.Future[None] | None = None
        self._recent: deque[float] = deque(maxlen=round(_BASELINE_SECONDS / self._period))
        self._ends = 0.0
        self._offset = time.time() - self.now
        self._stepped = self.now  # When the controller last looked, here or at another copy.
        self._told_watts: float | None = None
        self.log = PowerLog()
        self.watts = 0.0  # Of the whole site.
        self._serving_watts = 0.0
        self.working = 0
        self.metered = 0  # Servers whose power is measured rather than estimated.

    @property
    def now(self) -> float:
        return time.monotonic() * self.speed

    @property
    def unix_time(self) -> float:
        return self.now + self._offset

    @property
    def phase(self) -> Phase:
        return self._controller.phase

    @property
    def usual_watts(self) -> float:
        """Average power of the last minute."""
        if len(self._recent) < (self._recent.maxlen or 0):
            raise NotReady
        return sum(self._recent) / len(self._recent)

    def start_event(self, watts: float, seconds: float) -> None:
        """Hold power at or below ``watts``. Replaces an event that is still going on."""
        self._ends = self.now + seconds
        self._controller.start_event(self.now, watts, seconds)
        log.info("grid event: at most %.1f kW for %.0f minutes", watts / 1e3, seconds / 60)

    @property
    def seconds_left(self) -> float:
        return max(0.0, self._ends - self.now) if self.phase is Phase.EVENT else 0.0

    def end_event(self) -> None:
        self._controller.end_event()

    @property
    def plans(self) -> bool:
        """Whether a plan for the whole event is being followed."""
        return self._controller.course.found

    # The copies of the gateway that do not lead know all of this too, so that they can take over.

    def memory(self) -> dict[str, Any]:
        """All that another copy needs to carry on."""
        return {
            "now": self.now,
            "stepped": self._stepped,
            "ends": self._ends,
            "watts": self._serving_watts,
            "training": self._fleet.training.memory(),
            "building": self._fleet.building.memory() if self._fleet.building else None,
            "battery": self._fleet.battery.memory() if self._fleet.battery else None,
            "recent": list(self._recent),
            "controller": self._controller.save(),
        }

    def recall(self, memory: dict[str, Any]) -> None:
        """Take over the memory of another copy, which has just been sent."""
        shift = self.now - memory["now"]  # Every copy measures time from a moment of its own.
        self._controller.restore(memory["controller"], shift)
        self._stepped = memory["stepped"] + shift
        self._ends = memory["ends"] + shift
        self._told_watts = memory["watts"]
        self._fleet.training.recall(memory["training"])
        if self._fleet.building is not None:
            self._fleet.building.recall(memory["building"])
        if self._fleet.battery is not None:
            self._fleet.battery.recall(memory["battery"])
        self._recent.clear()
        self._recent.extend(memory["recent"])

    async def _measure(self, seconds: float) -> None:
        fleet = self._fleet
        watts, estimated = await fleet.read_watts()
        self.metered = len(fleet.servers) - estimated
        self.working = len(fleet.working)
        if estimated and not fleet.others.leading and self._told_watts is not None:
            watts = self._told_watts
        self._serving_watts = watts
        self.watts = watts + fleet.training.watts
        if fleet.building is not None:
            fleet.building.measure(seconds, self.watts)
            self.watts += fleet.building.power.total
        if fleet.battery is not None:
            self.watts += fleet.battery.watts
        self.log.add(self.unix_time, seconds, self.watts)

    async def watch(self, seconds: float) -> None:
        """What a copy does once a second while another one leads."""
        await self._measure(seconds)
        self._fleet.release(seconds)

    async def step(self, seconds: float) -> None:
        fleet = self._fleet
        await self._measure(seconds)
        working = self.working
        if working == 0:
            return
        if self.phase is Phase.NORMAL:
            self._recent.append(self.watts)
        before = self.phase
        now = self.now
        since, self._stepped = max(seconds, now - self._stepped), now
        orders = self._controller.step(
            Observation(
                now=now,
                seconds=since,
                watts=self._serving_watts,
                working=working,
                asleep=fleet.asleep,
                held=fleet.others.held(fleet.held),
                settings=fleet.settings,
                totals=fleet.others.totals(fleet.totals),
            ),
            fleet.training.seen(),
            fleet.building.power if fleet.building else BuildingPower(),
            fleet.battery.seen if fleet.battery else BatterySeen(),
        )
        if fleet.building is not None:
            fleet.building.allow_warmer(orders.warmer_kelvin)
        if fleet.battery is not None:
            fleet.battery.order = orders.battery
        if orders.serving is not None:
            fleet.apply(orders.serving)
        if fleet.training.all and (self._passing_on is None or self._passing_on.done()):
            # An agent that does not answer must not hold up the next step.
            self._passing_on = asyncio.ensure_future(self._tell_jobs(orders.training))
        fleet.release(seconds)
        if self.phase is not before:
            log.info("%s is over, now %s", before.name.lower(), self.phase.name.lower())
        fleet.others.tell()

    async def _tell_jobs(self, orders: list[TrainingOrder]) -> None:
        others = self._fleet.others
        term = others.term
        if not others.may_steer():
            return
        if not await self._fleet.training.apply(orders, term) and term == others.term:
            others.overruled()

    async def run(self) -> None:
        last = self.now
        while True:
            await asyncio.sleep(max(0.0, last + self._period - self.now) / self.speed)
            now = self.now
            try:
                leading = self._fleet.others.leading
                await (self.step if leading else self.watch)(now - last)
            except Exception:
                # Steering has to go on, whatever happened to one observation.
                log.exception("a control step failed")
            last = now

    def status(self) -> dict[str, Any]:
        controller = self._controller
        serving = controller.serving
        event = self.phase is Phase.EVENT
        return {
            "phase": self.phase.name.lower(),
            "watts": round(self.watts),
            "metered_servers": self.metered,
            "target_watts": round(controller.target_watts) if event else None,
            "seconds_left": round(self.seconds_left) if event else None,
            "shortfall_watts": round(controller.shortfall_watts),
            "ceiling_watts": round(serving.ceiling_watts),
            "effort": round(serving.plan.effort, 2),
            "plans_ahead": self.plans,
            "training": self._fleet.training.status(),
            "building": self._fleet.building.status() if self._fleet.building else None,
            "battery": self._fleet.battery.status() if self._fleet.battery else None,
            "held_requests": self._fleet.others.held(self._fleet.held),
            "servers": [
                {
                    "url": server.url,
                    "state": server.state.value,
                    "takes": [
                        name
                        for name, takes in zip(
                            ("urgent", "standard", "flexible"), server.duty.takes, strict=True
                        )
                        if takes
                    ],
                    "clock": round(server.duty.clock, 2),
                    "requests": len(server.jobs) + server.elsewhere.requests,
                }
                for server in self._fleet.servers
            ],
        }
