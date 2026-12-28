"""Measures the live fleet once a second and lets the controller steer it."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from typing import Any

from ebb._engine import (
    Controller,
    ControllerConfig,
    FleetConfig,
    Observation,
    Phase,
)
from ebb.gateway.config import Config
from ebb.gateway.servers import LiveFleet

log = logging.getLogger("ebb.gateway")

_BASELINE_SECONDS = 60


class NotReady(Exception):
    """There is no recent power to compare with yet."""


class Operator:
    def __init__(self, config: Config, fleet: LiveFleet) -> None:
        self._fleet = fleet
        self._speed = config.speed
        self._period = ControllerConfig().period_seconds
        simulated = FleetConfig()
        simulated.servers = len(fleet.servers)
        self._controller = Controller(ControllerConfig(), simulated)
        self._recent: deque[float] = deque(maxlen=round(_BASELINE_SECONDS / self._period))
        self._ends = 0.0
        self.watts = 0.0
        self.metered = 0  # Servers whose power is measured rather than estimated.

    @property
    def now(self) -> float:
        return time.monotonic() * self._speed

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

    async def step(self, seconds: float) -> None:
        fleet = self._fleet
        readings = await asyncio.gather(*(server.read_watts() for server in fleet.servers))
        self.metered = sum(reading is not None for reading in readings)
        self.watts = sum(
            server.estimate_watts(fleet.hardware) if reading is None else reading
            for server, reading in zip(fleet.servers, readings, strict=True)
        )
        working = len(fleet.working)
        if working == 0:
            return
        if self.phase is Phase.NORMAL:
            self._recent.append(self.watts)
        before = self.phase
        settings = self._controller.step(
            Observation(
                now=self.now,
                seconds=seconds,
                watts=self.watts,
                working=working,
                asleep=fleet.asleep,
                held=fleet.held,
                settings=fleet.settings,
                totals=fleet.totals,
            )
        )
        if settings is not None:
            fleet.apply(settings)
        fleet.release(seconds)
        if self.phase is not before:
            log.info("%s is over, now %s", before.name.lower(), self.phase.name.lower())

    async def run(self) -> None:
        last = self.now
        while True:
            await asyncio.sleep(max(0.0, last + self._period - self.now) / self._speed)
            now = self.now
            try:
                await self.step(now - last)
            except Exception:
                # Steering has to go on, whatever happened to one observation.
                log.exception("a control step failed")
            last = now

    def status(self) -> dict[str, Any]:
        controller = self._controller
        event = self.phase is Phase.EVENT
        return {
            "phase": self.phase.name.lower(),
            "watts": round(self.watts),
            "metered_servers": self.metered,
            "target_watts": round(controller.target_watts) if event else None,
            "seconds_left": round(self.seconds_left) if event else None,
            "shortfall_watts": round(controller.shortfall_watts),
            "ceiling_watts": round(controller.ceiling_watts),
            "effort": round(controller.plan.effort, 2),
            "held_requests": self._fleet.held,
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
                    "requests": len(server.jobs),
                }
                for server in self._fleet.servers
            ],
        }
