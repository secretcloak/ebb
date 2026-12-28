"""Runs a simulated grid event at one or more of several data centers that can share work."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from ebb._engine import (
    Bid,
    Group,
    GroupSite,
    Histogram,
    Phase,
    Priority,
    Replay,
    SharingConfig,
    SiteConfig,
    SiteControllerConfig,
)
from ebb.events import (
    BASELINE_SECONDS,
    METERING_SECONDS,
    RESPONSE_SECONDS,
    WARM_UP_SECONDS,
    _highest_mean,
)

GPUS_PER_SERVER = 8
BIDS = 12  # Levels of power for which a site says what it would lose.


@dataclass(frozen=True)
class SiteResult:
    """What the event meant for one site. Power is in watts.

    The slowdowns compare the slowest 1% of the requests that it answered with those that it would
    have answered without any event.
    """

    baseline: float
    target: float | None  # None: the grid did not ask it.
    reached_after: int | None
    highest_interval: float
    highest_minute: float
    urgent_total: float
    standard_total: float
    training_gpu_seconds: float
    waiting_gpu_seconds: float
    power: npt.NDArray[np.float64]
    serving: npt.NDArray[np.float64]  # The part that answers requests,
    training: npt.NDArray[np.float64]  # the part that trains,
    battery: npt.NDArray[np.float64]  # and what the battery takes, or gives if it is below zero.

    @property
    def kept(self) -> bool:
        if self.target is None:
            return True
        in_time = self.reached_after is not None and self.reached_after <= RESPONSE_SECONDS
        return in_time and self.highest_interval <= self.target


@dataclass(frozen=True)
class GroupResult:
    sites: list[SiteResult]
    # How much longer the slowest 1% of all requests took, wherever they were answered.
    urgent_total: float
    standard_total: float
    moved: int  # Requests that were answered elsewhere.

    @property
    def power(self) -> npt.NDArray[np.float64]:
        """Of all sites together."""
        return np.asarray(sum(site.power for site in self.sites))

    @property
    def highest_interval(self) -> float:
        """The highest average of all sites together, over the time that is metered."""
        return _highest_mean(self.power[RESPONSE_SECONDS:], METERING_SECONDS)

    @property
    def postponed_gpu_hours(self) -> float:
        work = sum(s.training_gpu_seconds + s.waiting_gpu_seconds for s in self.sites)
        return work / 3600


def _warm_up(group: Group) -> list[float]:
    """Runs the sites until the event could begin. Returns their average power before it."""
    everyone = range(len(group))
    power: list[list[float]] = [[] for _ in everyone]
    machines: list[list[float]] = [[] for _ in everyone]

    def second() -> None:
        for i, drawn in enumerate(group.second()):
            power[i].append(drawn.total)
            machines[i].append(drawn.machines)

    for _ in range(WARM_UP_SECONDS - BASELINE_SECONDS):
        second()
    for i in everyone:
        building = group.site(i).building
        if building is not None:  # Its water would need an hour to warm up.
            building.settle(float(np.mean(machines[i][-60:])))
    for _ in range(BASELINE_SECONDS):
        second()
    return [float(np.mean(p[-BASELINE_SECONDS:])) for p in power]


def collect_bids(
    replay: Replay, sites: Sequence[SiteConfig], starts: Sequence[int], minutes: int = 60
) -> list[list[Bid]]:
    """What each site expects to lose at different levels of power, in seconds of GPU time.

    The sites say it at the moment when ``run_group_event`` with the same sites would begin.
    """
    settings = SiteControllerConfig()
    settings.plan_ahead = True
    members = [
        GroupSite(config, start - WARM_UP_SECONDS)
        for config, start in zip(sites, starts, strict=True)
    ]
    group = Group(members, replay, settings, SharingConfig())
    group.share_work(False)
    baseline = _warm_up(group)
    for i, usual in enumerate(baseline):
        group.controller(i).start_event(group.site(i).now, usual, minutes * 60)
    group.second()
    return [group.controller(i).bids(BIDS) for i in range(len(sites))]


def run_group_event(
    replay: Replay,
    sites: Sequence[SiteConfig],
    starts: Sequence[int],
    cuts: Sequence[float | None] = (),
    minutes: int = 60,
    share_work: bool = True,
    plan_ahead: bool = True,
    most_watts: Sequence[float] | None = None,
    sharing: SharingConfig | None = None,
    watts: Sequence[float | None] = (),
    together: float | None = None,
    cut_off: Sequence[int] = (),
) -> GroupResult:
    """Asks some of the sites for a cut, all at the same moment.

    ``starts`` is the moment of the recording that every site is at when the event begins, so that
    sites can be in different time zones. ``cuts`` has the share of its power that each site gives
    up, or None. Instead of that, ``watts`` can have the limit of each site, or ``together`` one
    limit for all of them, which they divide between them.

    A site takes no work that would bring it above its ``most_watts``. The sites in ``cut_off`` do
    not hear of the event and go on as usual.
    """
    settings = SiteControllerConfig()
    settings.plan_ahead = plan_ahead
    limits = most_watts or [0.0] * len(sites)
    members = [
        GroupSite(config, start - WARM_UP_SECONDS, most)
        for config, start, most in zip(sites, starts, limits, strict=True)
    ]
    group = Group(members, replay, settings, sharing or SharingConfig())
    group.share_work(share_work)
    everyone = range(len(sites))
    baseline = _warm_up(group)
    power: list[list[float]] = [[] for _ in everyone]
    parts: list[list[tuple[float, float, float]]] = [[] for _ in everyone]

    def second() -> None:
        for i, drawn in enumerate(group.second()):
            power[i].append(drawn.total)
            parts[i].append((drawn.serving, sum(drawn.training), drawn.battery))

    targets = [None] * len(sites) if together is not None else list(watts)
    if cuts:
        targets = [
            None if cut is None else before * (1 - cut)
            for before, cut in zip(baseline, cuts, strict=True)
        ]
    twin = group.twin()
    for each in (group, twin):
        for i in everyone:
            each.site(i).fleet.clear_quality()
    for i in cut_off:
        group.cut_off(i)
    if together is not None:
        group.start_event(together, minutes * 60)
    for i, target in enumerate(targets):
        if target is not None and i not in cut_off:
            group.controller(i).start_event(group.site(i).now, target, minutes * 60)
    waiting = [0.0 for _ in everyone]
    for _ in range(minutes * 60):
        second()
        twin.second()
        for i in everyone:
            if group.controller(i).phase == Phase.EVENT:
                waiting[i] += group.controller(i).waiting_gpus

    def result(i: int) -> SiteResult:
        event, target = np.array(power[i]), targets[i]
        below = np.flatnonzero(event <= target) if target is not None else np.array([0])
        serving, training, battery = np.array(parts[i]).T
        ours, usual = group.site(i), twin.site(i)

        def slowdown(priority: Priority) -> float:
            now, before = ours.fleet.quality(priority), usual.fleet.quality(priority)
            return float(now.total.quantile(0.99) / before.total.quantile(0.99))

        behind = sum(
            (before.steps - job.steps) * kind.step_seconds * kind.servers * GPUS_PER_SERVER
            for job, before, kind in zip(
                ours.training, usual.training, sites[i].training, strict=True
            )
        )
        return SiteResult(
            baseline=baseline[i],
            target=target,
            reached_after=int(below[0]) + 1 if below.size else None,
            highest_interval=_highest_mean(event[RESPONSE_SECONDS:], METERING_SECONDS),
            highest_minute=_highest_mean(event, 60),
            urgent_total=slowdown(Priority.URGENT),
            standard_total=slowdown(Priority.STANDARD),
            training_gpu_seconds=behind,
            waiting_gpu_seconds=waiting[i],
            power=event,
            serving=serving,
            training=training,
            battery=battery,
        )

    def slowdown(priority: Priority) -> float:
        slowest = []
        for each in (group, twin):
            all_sites = Histogram()
            for i in everyone:
                all_sites.merge(each.site(i).fleet.quality(priority).total)
            slowest.append(all_sites.quantile(0.99))
        return slowest[0] / slowest[1]

    return GroupResult(
        [result(i) for i in everyone],
        slowdown(Priority.URGENT),
        slowdown(Priority.STANDARD),
        group.moved,
    )
