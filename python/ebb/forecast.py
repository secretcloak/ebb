"""Forecasts the work that will arrive in the next hours.

The method is deliberately simple: take the last day of the same kind (working day or weekend), and
scale it by how much busier or quieter the last half hour was than the same half hour then.
``experiments/forecast_errors.py`` compares it with other methods.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from ebb._engine import Replay, ServiceRecording

STEP = 300  # Seconds in one step of a series.
DAY = 86_400 // STEP
LEVEL_STEPS = 6  # The current level is the average of the last half hour.

Series = npt.NDArray[np.float64]


@dataclass(frozen=True)
class Load:
    """Work that arrived at one service in each step, from the Unix time ``start``."""

    start: int
    requests: Series
    prompt_tokens: Series
    answer_tokens: Series

    @property
    def end(self) -> int:
        return self.start + STEP * len(self.requests)

    def between(self, first: int, last: int) -> Load:
        """The steps from Unix time ``first`` up to, and not including, ``last``."""
        if not self.start <= first <= last <= self.end or (first - self.start) % STEP:
            raise ValueError(f"no whole steps from {first} to {last} in this load")
        steps = slice((first - self.start) // STEP, (last - self.start) // STEP)
        return Load(
            first, self.requests[steps], self.prompt_tokens[steps], self.answer_tokens[steps]
        )

    def until(self, now: int) -> Load:
        """What was known at ``now``."""
        return self.between(self.start, now)


Forecast = Callable[[Load, int], Load]


def recorded_load(service: ServiceRecording, bin_seconds: int = 10) -> Load:
    """The load of a whole recording.

    A recording holds the average request size of each hour. A forecast made in the middle of one
    would know its average too early, so experiments make forecasts on the hour.
    """
    per_step = STEP // bin_seconds
    steps = len(service.counts) // per_step
    requests = service.counts[: steps * per_step].reshape(steps, per_step).sum(axis=1).astype(float)
    sizes = np.repeat(np.array(service.mean_sizes), 3600 // STEP, axis=0)[:steps]
    return Load(service.start, requests, requests * sizes[:, 0], requests * sizes[:, 1])


def is_weekend(time: npt.NDArray[np.int64]) -> npt.NDArray[np.bool_]:
    """Whether these Unix times fall on a Saturday or Sunday in UTC. 1 January 1970 was Thursday."""
    return np.asarray((time // 86_400 + 3) % 7 >= 5)


def _days_back(start: int, now: int, steps: npt.NDArray[np.int64]) -> npt.NDArray[np.int64]:
    """How many days before each step the last day of the same kind was.

    ``now`` is the number of known steps. Where no earlier day of the kind is known, the answer is
    the last day of any kind.
    """
    kind = is_weekend(start + STEP * steps)
    result = np.zeros(len(steps), dtype=np.int64)
    fallback = np.zeros(len(steps), dtype=np.int64)
    for back in range(1, now // DAY + 2):
        earlier = steps - back * DAY
        known = (earlier >= 0) & (earlier < now)
        fallback[(fallback == 0) & known] = back
        same = is_weekend(start + STEP * earlier) == kind
        result[(result == 0) & known & same] = back
    return np.where(result > 0, result, fallback)


def same_kind_of_day(past: Load, steps: int) -> Load:
    """Forecasts the next ``steps`` steps after ``past``, which must hold more than a day."""
    now = len(past.requests)
    if now < DAY + LEVEL_STEPS:
        raise ValueError("a forecast needs a day and a half hour of history")
    ahead = np.arange(now, now + steps)
    sources = ahead - DAY * _days_back(past.start, now, ahead)
    recent = np.arange(now - LEVEL_STEPS, now)
    # One reference for the whole half hour, so that it is compared with a real half hour.
    back = int(_days_back(past.start, now - LEVEL_STEPS, recent[-1:])[0])
    before = recent - DAY * back
    before = before[before >= 0]

    def extend(series: Series) -> Series:
        usual = series[before].mean()
        level = series[recent].mean() / usual if usual > 0 else 1.0
        return np.asarray(series[sources] * level)

    return Load(
        past.end, extend(past.requests), extend(past.prompt_tokens), extend(past.answer_tokens)
    )


def work_ahead(replay: Replay, start: int, minutes: int, known: bool = False) -> Series:
    """The answer tokens that both services will be asked for in each minute after ``start``.

    This is a forecast from what came before. If the future is ``known``, it is what really came.
    """
    work = np.zeros(minutes)
    first = start // STEP * STEP  # The last step that was complete.
    steps = -(-(start - first + 60 * minutes) // STEP) + 1
    middles = first + STEP * (np.arange(steps) + 0.5)
    times = start + 60 * (np.arange(minutes) + 0.5)
    for service in replay.services:
        load = recorded_load(service, replay.bin_seconds)
        if known:
            ahead = load.between(first, first + STEP * steps)
        else:
            ahead = same_kind_of_day(load.until(first), steps)
        work += np.interp(times, middles, ahead.answer_tokens)
    return work
