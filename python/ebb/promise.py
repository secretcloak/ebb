"""Decides how large a power cut can safely be promised.

A promise says: if you ask in this window, power will be at or below this level. Ebb makes one in
three steps.

1. Forecast the traffic of the window.
2. Work out the lowest power at which the fleet could still serve that traffic within its limits.
3. Raise that level by a margin learned from the past. For every earlier window, compare the level
   that was forecast then with the level that the fleet could really hold. The margin is what would
   have covered the chosen share of them. This is split conformal prediction: it assumes nothing
   about the shape of the errors, only that the next one is like the earlier ones.

A promise is for a cut that lasts the whole window. Cuts of less than about 15 minutes cannot go as
deep, because servers do not go to sleep for so short a time.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from ebb._engine import Demand, FleetConfig, PlanLimits, Planner
from ebb.forecast import DAY, LEVEL_STEPS, STEP, Forecast, Load, Series, same_kind_of_day

MOST_EFFORT = 3.0
HOUR = 3600
SHORTEST = 1800  # Seconds of the shortest promise.


@dataclass(frozen=True)
class Service:
    """One service: the share of its requests with each priority, and its traffic so far."""

    mix: Sequence[float]
    load: Load


@dataclass(frozen=True)
class Promise:
    """Power stays at or below ``watts`` from ``start`` for ``seconds``, if the grid asks."""

    made_at: int
    start: int
    seconds: int
    watts: float
    usual_watts: float  # Forecast for the window without an event.
    forecast_watts: float  # The lowest level according to the forecast, before the margin.
    confidence: float
    past_windows: int  # How many earlier windows the margin rests on.

    @property
    def cut(self) -> float:
        return self.usual_watts - self.watts

    @property
    def margin(self) -> float:
        return self.watts / self.forecast_watts - 1


def windows_needed(confidence: float) -> int:
    """The fewest past windows from which this confidence can be claimed."""
    return math.ceil(confidence / (1 - confidence) - 1e-9)


def conformal_limit(scores: Sequence[float], confidence: float) -> float | None:
    """A limit that the next score stays within with at least this confidence, or ``None``.

    It holds if the next score is equally likely to take any place among the earlier ones.
    """
    rank = math.ceil((len(scores) + 1) * confidence - 1e-9)
    return sorted(scores)[rank - 1] if 0 < rank <= len(scores) else None


class PowerModel:
    """Turns traffic into the power of a fleet, usual and lowest, with the engine's planner."""

    def __init__(self, fleet: FleetConfig, limits: PlanLimits | None = None) -> None:
        self._planner = Planner(fleet.hardware, limits or PlanLimits(), fleet.servers)
        self._servers = fleet.servers
        self._scale = fleet.traffic_scale

    def _demand(self, services: Sequence[Service], step: int) -> list[Demand]:
        demand = []
        for priority in range(3):
            total = Demand()
            for service in services:
                per_second = service.mix[priority] * self._scale / STEP
                total.requests += per_second * service.load.requests[step]
                total.prompt_tokens += per_second * service.load.prompt_tokens[step]
                total.answer_tokens += per_second * service.load.answer_tokens[step]
            demand.append(total)
        return demand

    def watts(self, services: Sequence[Service]) -> tuple[Series, Series]:
        """Usual and lowest power for every step of the services' loads, which must align."""
        usual, lowest = [], []
        for step in range(len(services[0].load.requests)):
            demand = self._demand(services, step)
            usual.append(self._planner.normal(demand).watts)
            lowest.append(self._planner.at_effort(demand, MOST_EFFORT).watts)
        return np.array(usual), np.array(lowest)


class PromiseEngine:
    """Makes promises for a fleet, an hour ahead by default.

    ``held`` is the record of what the fleet could really hold: for every step since ``held_start``,
    its power at the deepest cut allowed. In operation it comes from past events, and from running
    the fleet's digital twin on the traffic that has just passed.
    """

    def __init__(
        self,
        model: PowerModel,
        services: Sequence[Service],
        held: Series,
        held_start: int,
        lead: int = HOUR,
        forecast: Forecast = same_kind_of_day,
    ) -> None:
        self._model = model
        self._services = services
        self._held = held
        self._held_start = held_start
        self._lead = lead
        self._forecast = forecast
        self._forecasts: dict[tuple[int, int], tuple[Series, Series]] = {}

    def expect(self, now: int, steps: int) -> tuple[Series, Series]:
        """Usual and lowest power, as forecast at ``now`` for a window of ``steps``."""
        key = (now, steps)
        if key not in self._forecasts:
            skip = self._lead // STEP
            ahead = []
            for service in self._services:
                load = self._forecast(service.load.until(now), skip + steps)
                ahead.append(Service(service.mix, load.between(now + self._lead, load.end)))
            self._forecasts[key] = self._model.watts(ahead)
        return self._forecasts[key]

    def first_forecast(self) -> int:
        """The first full hour at which there is enough history for a forecast."""
        latest = max(service.load.start for service in self._services)
        return -(-(latest + STEP * (DAY + LEVEL_STEPS)) // HOUR) * HOUR

    def record(self, start: int, seconds: int) -> Series:
        """What the fleet could hold in every step of a past window."""
        first = (start - self._held_start) // STEP
        window = self._held[first : first + seconds // STEP]
        if first < 0 or len(window) < seconds // STEP:
            raise ValueError("this window is not in the record")
        return window

    def lowest_level(self, start: int, seconds: int) -> float:
        """The lowest level that could have been promised for a past window, with hindsight."""
        return float(self.record(start, seconds).max())

    def scores(self, now: int, seconds: int) -> list[float]:
        """Real level over forecast level, for every hourly window that had ended by ``now``."""
        result = []
        made_at = self.first_forecast()
        while made_at + self._lead + seconds <= now:
            _, lowest = self.expect(made_at, seconds // STEP)
            start = made_at + self._lead
            if start >= self._held_start:
                result.append(self.lowest_level(start, seconds) / float(lowest.max()))
            made_at += HOUR
        return result

    def promise(self, now: int, seconds: int, confidence: float = 0.95) -> Promise | None:
        """The largest safe promise, or ``None`` if nothing can be promised yet.

        ``now`` must be a full hour. The answer is ``None`` when too few windows have passed to
        claim the confidence, and when the safe level is no lower than the usual one.
        """
        if not 0 < confidence < 1:
            raise ValueError(f"confidence must be between 0 and 1, not {confidence}")
        if now % HOUR or seconds < SHORTEST or seconds % STEP:
            raise ValueError(
                "promises are made on the hour, for 30 minutes or more in steps of five"
            )
        past = self.scores(now, seconds)
        limit = conformal_limit(past, confidence)
        if limit is None:
            return None
        usual, lowest = self.expect(now, seconds // STEP)
        promise = Promise(
            made_at=now,
            start=now + self._lead,
            seconds=seconds,
            watts=float(lowest.max()) * limit,
            usual_watts=float(usual.mean()),
            forecast_watts=float(lowest.max()),
            confidence=confidence,
            past_windows=len(past),
        )
        return promise if promise.cut > 0 else None
