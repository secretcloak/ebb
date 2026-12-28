"""A line fails: what do the others carry from second to second, with and without a cut?

`ebb.hosting` plans for a cut that is simply there after a minute. Here the power of the data center
is the one that Ebb's own simulated site draws, with everything that goes on in it.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from ebb.hosting import HOLDING, Planner, Schedule

Array = npt.NDArray[np.float64]


@dataclass(frozen=True)
class Overload:
    """The lines while a data center answers a failure."""

    branch: int  # The one that failed.
    line: int  # The one that carries the most of its limit at any time.
    seconds: Array  # Since the failure.
    megawatts: Array  # Of the data center.
    loading: Array  # What that line carries at each of these times, as a share of its limit.
    highest: Array  # The most that any line carries.
    lowest_voltage: Array
    solved: bool

    def seconds_above(self, share: float = 1.0) -> float:
        """How long some line carried more than this share of its limit."""
        steps = np.diff(self.seconds, append=self.seconds[-1])
        return float(steps[self.highest > share].sum())


def moments(seconds: int, every: int) -> npt.NDArray[np.int64]:
    """Every second at first, when everything happens, and fewer later."""
    first = min(seconds, 120)
    return np.concatenate([np.arange(first), np.arange(first, seconds, every)])


def fail(
    planner: Planner,
    schedule: Schedule,
    branch: int,
    shares: Array,
    delay: int = 0,
    every: int = 10,
) -> Overload:
    """Lets a line fail while the data center draws its full power.

    ``shares`` is its power in every second after the call, as a share of that. The call comes
    ``delay`` seconds after the failure. Without a cut it is just 1 for all the time.
    """
    shares = np.concatenate([np.ones(delay), shares])
    times = moments(len(shares), every)
    limit, network = planner.limit, planner.network
    generation = [*schedule.generation, HOLDING]
    loading = np.zeros((len(times), len(limit)))
    voltage = np.zeros(len(times))
    solved = True
    network.set_in_service(branch, False)
    try:
        for i, time in enumerate(times):
            planner.draw(schedule.megawatts * float(shares[time]))
            flow = network.flow(generation)
            solved = solved and flow.solved
            # Without an answer the voltage has collapsed, which is worse than any overload.
            loading[i] = np.array(flow.mva) / limit if flow.solved else np.inf
            voltage[i] = min(flow.voltage)
    finally:
        network.set_in_service(branch, True)
    line = int(loading.max(axis=0).argmax())
    return Overload(
        branch=branch,
        line=line,
        seconds=times.astype(np.float64),
        megawatts=schedule.megawatts * shares[times],
        loading=loading[:, line],
        highest=loading.max(axis=1),
        lowest_voltage=voltage,
        solved=solved,
    )
