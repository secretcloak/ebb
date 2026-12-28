"""Runs one simulated grid event, next to a twin of the same data center without the event."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from ebb._engine import (
    BatteryConfig,
    BuildingConfig,
    Controller,
    ControllerConfig,
    Fleet,
    FleetConfig,
    Phase,
    Priority,
    Replay,
    Site,
    SiteConfig,
    SiteController,
    SiteControllerConfig,
    TrainingJobConfig,
)

WARM_UP_SECONDS = 600
BASELINE_SECONDS = 300
RESPONSE_SECONDS = 60
METERING_SECONDS = 300


@dataclass(frozen=True)
class EventResult:
    """What one event did. Power is in watts and time in seconds.

    The slowdowns compare the slowest 1% of requests with the twin: 1.1 means 10% slower. For every
    training job, ``training_delay`` is how far it is behind the twin at the end, and
    ``repeated_steps`` how much work it had to do twice. ``waiting_gpu_seconds`` is the GPU time
    that flexible requests would have used if they had not waited.
    """

    baseline: float
    target: float
    reached_after: int | None
    average: float
    highest_interval: float
    shortfall: float
    urgent_first_token: float
    urgent_total: float
    standard_total: float
    held: int
    longest_hold: float
    recovered_after: int | None
    highest_minute_before: float
    highest_minute_after: float
    highest_minute_after_twin: float
    training_delay: list[float]
    waiting_gpu_seconds: float
    repeated_steps: list[int]
    power: npt.NDArray[np.float64]
    twin_power: npt.NDArray[np.float64]
    machines: npt.NDArray[np.float64]  # Without losses, cooling and battery.
    training: npt.NDArray[np.float64]  # The part of the machines that train.
    battery: npt.NDArray[np.float64]  # What it adds, so less than zero while it helps.

    @property
    def kept(self) -> bool:
        """At or below the target within a minute, and in every five minutes after that."""
        in_time = self.reached_after is not None and self.reached_after <= RESPONSE_SECONDS
        return in_time and self.highest_interval <= self.target


def _highest_mean(values: npt.NDArray[np.float64], window: int) -> float:
    sums = np.cumsum(np.concatenate([[0.0], values]))
    return float(np.max(sums[window:] - sums[:-window]) / window)


def hold_lowest(
    replay: Replay, start: int, seconds: int, step: int, config: FleetConfig | None = None
) -> npt.NDArray[np.float64]:
    """The power of a fleet kept at the deepest cut allowed, averaged over every ``step`` seconds.

    The fleet warms up before ``start``, and the first ten minutes of the cut are left out if the
    recording allows it, so the result starts at ``start``.
    """
    config = config or FleetConfig()
    settle = min(WARM_UP_SECONDS, max(0, start - WARM_UP_SECONDS - replay.common_start))
    fleet = Fleet(config, replay, start - WARM_UP_SECONDS - settle)
    controller = Controller(ControllerConfig(), config)
    for _ in range(WARM_UP_SECONDS):
        controller.step(fleet, fleet.advance(1))
    controller.start_event(fleet, 1.0, settle + seconds + 86_400)
    power = []
    for _ in range(settle + seconds):
        power.append(fleet.advance(1))
        controller.step(fleet, power[-1])
    return np.array(power[settle:]).reshape(-1, step).mean(axis=1)


def run_event(
    replay: Replay,
    start: int,
    cut: float | None = None,
    minutes: int = 30,
    recovery_minutes: int = 60,
    config: FleetConfig | None = None,
    controller_config: ControllerConfig | None = None,
    watts: float | None = None,
    training: Sequence[TrainingJobConfig] = (),
    building: BuildingConfig | None = None,
    battery: BatteryConfig | None = None,
    believed: SiteConfig | None = None,
    plan_ahead: bool = False,
    traffic: Sequence[float] = (),
    adviser: Callable[[SiteController, int], None] | None = None,
) -> EventResult:
    """Asks the simulated data center for a power cut and measures what happens.

    ``start`` is the Unix time at which the event begins. The target is either ``watts``,
    or a ``cut`` as a share of the average power of the five minutes before, and counts for requests
    and ``training`` jobs together, and for the ``building`` around them and a ``battery``
    if there is one.

    The controller sees only what an operator could measure. It takes the site for what it is, or
    for what is ``believed``. If it does not know about a building, it gets the target of the
    machines, as if the building always took the same share. With ``plan_ahead`` it plans the whole
    event, and otherwise it goes through a list of levels. For its plan it expects as much
    ``traffic`` as this says, minute by minute from ``start`` on in any unit, or as much as now. An
    ``adviser`` is called in every minute of the event, and may propose something else.
    """
    if (cut is None) == (watts is None):
        raise ValueError("give either a cut or a level in watts")
    if cut is not None and not 0 < cut < 1:
        raise ValueError(f"cut must be between 0 and 1, not {cut}")
    if minutes * 60 < RESPONSE_SECONDS + METERING_SECONDS:
        raise ValueError("an event must last at least 6 minutes")
    whole = SiteConfig(config or FleetConfig(), training, building, battery)
    settings = SiteControllerConfig()
    settings.plan_ahead = plan_ahead
    settings.serving = controller_config or ControllerConfig()
    site = Site(whole, replay, start - WARM_UP_SECONDS)
    fleet = site.fleet
    controller = SiteController(settings, believed or whole)
    power: list[float] = []
    machines: list[float] = []
    from_battery: list[float] = []
    for_training: list[float] = []

    def second() -> None:
        drawn = site.advance(1)
        power.append(drawn.total)
        machines.append(drawn.machines)
        from_battery.append(drawn.battery)
        for_training.append(sum(drawn.training))
        controller.step(site, drawn)

    for _ in range(WARM_UP_SECONDS - BASELINE_SECONDS):
        second()
    if site.building is not None:  # Its water would need an hour to warm up.
        site.building.settle(float(np.mean(machines[-60:])))
    for _ in range(BASELINE_SECONDS):
        second()
    baseline = float(np.mean(power[-BASELINE_SECONDS:]))
    target = watts if watts is not None else baseline * (1 - (cut or 0.0))
    twin = site.twin()
    fleet.clear_quality()
    twin.fleet.clear_quality()

    forgotten = building is not None and believed is not None and believed.building is None
    share = float(np.mean(machines[-BASELINE_SECONDS:])) / baseline if forgotten else 1.0
    controller.expect_traffic(site.now, list(traffic))
    controller.start_event(site.now, share * target, minutes * 60)
    shortfalls = []
    held = 0
    longest_hold = 0.0
    waiting = 0.0
    for i in range(minutes * 60):
        second()
        if adviser is not None and i % 60 == 0:
            adviser(controller, i // 60)
        shortfalls.append(controller.shortfall_watts)
        held = max(held, fleet.held)
        waiting += controller.waiting_gpus
        longest_hold = max(longest_hold, fleet.longest_hold)
    twin_power = [twin.advance(1).total for _ in range(minutes * 60)]

    def slowdown(priority: Priority, what: str) -> float:
        ours, usual = fleet.quality(priority), twin.fleet.quality(priority)
        return float(getattr(ours, what).quantile(0.99) / getattr(usual, what).quantile(0.99))

    urgent_first_token = slowdown(Priority.URGENT, "first_token")
    urgent_total = slowdown(Priority.URGENT, "total")
    standard_total = slowdown(Priority.STANDARD, "total")

    recovered_after = None
    for i in range(recovery_minutes * 60):
        second()
        longest_hold = max(longest_hold, fleet.longest_hold)
        if recovered_after is None and controller.phase == Phase.NORMAL:
            recovered_after = i + 1
    twin_power += [twin.advance(1).total for _ in range(recovery_minutes * 60)]

    drawn = np.array(power[WARM_UP_SECONDS:])
    event, after = drawn[: minutes * 60], drawn[minutes * 60 :]
    below = np.flatnonzero(event <= target)
    return EventResult(
        baseline=baseline,
        target=target,
        reached_after=int(below[0]) + 1 if below.size else None,
        average=float(event[RESPONSE_SECONDS:].mean()),
        highest_interval=_highest_mean(event[RESPONSE_SECONDS:], METERING_SECONDS),
        shortfall=float(np.mean(shortfalls[RESPONSE_SECONDS:-1])),
        urgent_first_token=urgent_first_token,
        urgent_total=urgent_total,
        standard_total=standard_total,
        held=held,
        longest_hold=longest_hold,
        recovered_after=recovered_after,
        highest_minute_before=_highest_mean(np.array(power[:WARM_UP_SECONDS]), 60),
        highest_minute_after=_highest_mean(after, 60) if after.size else 0.0,
        highest_minute_after_twin=(
            _highest_mean(np.array(twin_power[minutes * 60 :]), 60) if after.size else 0.0
        ),
        waiting_gpu_seconds=waiting,
        training_delay=[
            (usual.steps - job.steps) * kind.step_seconds
            for job, usual, kind in zip(site.training, twin.training, training, strict=True)
        ],
        repeated_steps=[job.repeated_steps for job in site.training],
        power=drawn,
        twin_power=np.array(twin_power),
        machines=np.array(machines[WARM_UP_SECONDS:]),
        training=np.array(for_training[WARM_UP_SECONDS:]),
        battery=np.array(from_battery[WARM_UP_SECONDS:]),
    )
