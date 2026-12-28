"""Scores a power cut the way the grid would: by PJM's rules, and as its market monitor proposes.

PJM runs the largest power grid in the United States. It pays customers to cut their load in an
emergency, and works out afterwards how much each one delivered. Its independent market monitor
argues that the method credits cuts that never happened, and recommends another.

Nobody can meter power that was not drawn, so both methods compare the meter with an estimate:

- The *peak load contribution* is one number for the whole year: the customer's load when the grid
  was busiest. PJM counts an hour's cut as that number less the load, and a load above it as zero.
- The *customer baseline* is what the same hours drew on earlier days, moved up or down to match the
  hours just before the event. The monitor compares it with the load in every five minutes, and lets
  an increase count against the customer.

Sources: PJM Open Access Transmission Tariff, sections 3.3A.2 and 3.3A.3, and Monitoring Analytics,
State of the Market Report for PJM, 2026 quarter 2, section 6. Loss factors are left out, because
they scale every term alike.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo

import numpy as np
import numpy.typing as npt

HOUR = 3600
LOW_USAGE = 0.25  # Days that used less than this share of the average are left out.
LOOK_BACK_DAYS = 45

Watts = npt.NDArray[np.float64]


@dataclass(frozen=True)
class Metered:
    """Average power in every ``step`` seconds from ``start``, in Unix time."""

    start: int
    step: int
    watts: Watts

    def between(self, start: int, end: int) -> Watts | None:
        """None if the record does not cover all of it."""
        first, after = (start - self.start) // self.step, (end - self.start) // self.step
        if first < 0 or after > len(self.watts):
            return None
        return self.watts[first:after]


def customer_baseline(
    usual: Metered, start: int, hours: int, zone: tzinfo, days_wanted: int | None = None
) -> tuple[Watts, int] | None:
    """The baseline for each hour of an event, and how many days it rests on.

    The rule takes the 5 most recent weekdays and averages the 4 with the highest use in the hours
    of the event. For a weekend it takes 2 of 3. It then adds the difference between the load and
    the baseline over the three hours that end one hour before the event. ``days_wanted`` asks for
    fewer days, for records that are shorter than the rule needs. The caller must leave holidays and
    earlier events out of ``usual``.
    """
    day = datetime.fromtimestamp(start, zone)
    weekend = day.weekday() >= 5
    recent, best = (3, 2) if weekend else (5, 4)
    if days_wanted is not None:
        recent = min(recent, days_wanted)
    shapes: list[tuple[Watts, Watts]] = []  # Load in the event hours, and in the hours before.
    for back in range(1, LOOK_BACK_DAYS + 1):
        other = day - timedelta(days=back)
        if (other.weekday() >= 5) != weekend:
            continue
        then = int(other.timestamp())
        during = usual.between(then, then + hours * HOUR)
        before = usual.between(then - 4 * HOUR, then - HOUR)
        if during is None or before is None:
            break
        shapes.append((during, before))
        if len(shapes) == recent:
            break
    now = usual.between(start - 4 * HOUR, start - HOUR)
    if now is None or len(shapes) < recent:
        return None
    average = np.mean([during.mean() for during, _ in shapes])
    eligible = [s for s in shapes if s[0].mean() >= LOW_USAGE * average]
    highest = sorted(eligible, key=lambda s: -s[0].mean())[:best]
    baseline = np.mean([during.reshape(hours, -1).mean(axis=1) for during, _ in highest], axis=0)
    adjustment = now.mean() - np.mean([before.mean() for _, before in highest])
    return baseline + adjustment, len(highest)


def peak_load_contribution(usual: Metered, peaks: Sequence[int]) -> float:
    """The average load in the hours when the whole grid was busiest. PJM uses five each summer."""
    hours = [usual.between(peak, peak + HOUR) for peak in peaks]
    if not hours or any(hour is None for hour in hours):
        raise ValueError("the record must cover every peak hour")
    return float(np.mean([hour.mean() for hour in hours if hour is not None]))


@dataclass(frozen=True)
class Score:
    """Power given up on average, in watts, and as a share of what was committed."""

    watts: float
    share: float


def pjm_score(load: Watts, level: float, peak: float) -> Score:
    """PJM's rule for a customer that commits to a level. ``load`` is hourly."""
    given = float(np.maximum(peak - load, 0).mean())
    return Score(given, given / (peak - level) if peak > level else float("nan"))


def monitor_score(load: Watts, level: float, baseline: Watts) -> Score:
    """The monitor's rule. ``load`` and ``baseline`` are for the same five minutes."""
    given = float((baseline - load).mean())
    committed = float((baseline - level).mean())
    return Score(given, given / committed if committed > 0 else float("nan"))
