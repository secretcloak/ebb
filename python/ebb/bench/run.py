"""Plays the events of the benchmark with a controller, and scores what it did."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from ebb._engine import Fleet, Hardware, PlanLimits, Priority, Replay, Site, SiteConfig
from ebb.bench import VERSION
from ebb.bench.protocol import Entry, EntryError, Json, Orders, describe, report
from ebb.bench.scenarios import (
    BROKEN_SERVERS,
    DEEPER,
    MINUTES,
    RECOVERY_MINUTES,
    SURPRISE_AFTER,
    Scenario,
)
from ebb.events import (
    BASELINE_SECONDS,
    METERING_SECONDS,
    RESPONSE_SECONDS,
    WARM_UP_SECONDS,
    _highest_mean,
)

URGENT_LIMIT = 1.3  # The slowest 1% may take this many times as long as without the event,
STANDARD_LIMIT = 2.0  # and those of standard requests this many times.
REBOUND_LIMIT = 1.02  # Of the highest minute before the event, or without it.


def tokens_per_gpu_hour() -> float:
    """What a GPU writes in an hour on a busy server. This turns late answers into GPU-hours."""
    hardware = Hardware()
    running = PlanLimits().most_running
    seconds = hardware.round_seconds + running * hardware.seconds_per_running
    return 3600 * running / seconds / hardware.gpus


@dataclass(frozen=True)
class Outcome:
    """What one event did. A slowdown of 1.1 means that the slowest 1% took 10% longer."""

    scenario: Scenario
    problem: str | None  # What the controller did wrong, if it broke the rules.
    kept: bool
    baseline_watts: float
    target_watts: float
    highest_watts: float  # Of any five minutes, against the target of that moment.
    urgent_slowdown: float
    standard_slowdown: float
    rebound: float  # The highest minute afterwards, against that before or without the event.
    postponed_gpu_hours: float
    most_gpu_hours: float  # If everything that can wait had waited.

    @property
    def score(self) -> float:
        """0 if the promise was broken or users suffered, 100 if no work had to wait."""
        fine = (
            self.kept
            and self.urgent_slowdown <= URGENT_LIMIT
            and self.standard_slowdown <= STANDARD_LIMIT
            and self.rebound <= REBOUND_LIMIT
        )
        if not fine:
            return 0.0
        return 100 * min(1.0, max(0.0, 1 - self.postponed_gpu_hours / self.most_gpu_hours))

    def row(self) -> Json:
        return {
            "event": self.scenario.name,
            "score": round(self.score, 1),
            "kept": self.kept,
            "baseline_kw": round(self.baseline_watts / 1e3, 1),
            "target_kw": round(self.target_watts / 1e3, 1),
            "highest_kw": round(self.highest_watts / 1e3, 1),
            "urgent_slowdown": round(self.urgent_slowdown, 3),
            "standard_slowdown": round(self.standard_slowdown, 3),
            "rebound": round(self.rebound, 3),
            "postponed_gpu_hours": round(self.postponed_gpu_hours, 1),
            "most_gpu_hours": round(self.most_gpu_hours, 1),
        } | ({"problem": self.problem} if self.problem else {})


def _held(power: npt.NDArray[np.float64], target: float) -> tuple[bool, float]:
    """Whether a limit was kept, by the rule of Ebb: within a minute, and in all five minutes."""
    highest = _highest_mean(power[RESPONSE_SECONDS:], METERING_SECONDS)
    in_time = bool(np.any(power[:RESPONSE_SECONDS] <= target))
    return in_time and highest <= target, highest


def _slowdown(fleet: Fleet, twin: Fleet, priority: Priority) -> float:
    ours, usual = fleet.quality(priority).total, twin.quality(priority).total
    return float(ours.quantile(0.99) / usual.quantile(0.99)) if ours.count else float("inf")


def play(replay: Replay, scenario: Scenario, start_entry: Callable[[Json], Entry]) -> Outcome:
    """One event, next to a twin of the site that nobody asks for a cut."""
    config = scenario.config()
    start = replay.common_start + round(scenario.hour * 3600)
    site = Site(config, replay, start - WARM_UP_SECONDS)
    orders = Orders(config)
    lowest_clock = config.fleet.hardware.lowest_clock
    entry = start_entry(describe(config))
    problem: str | None = None
    power: list[float] = []
    machines: list[float] = []
    event: Json | None = None
    called = deaf = False

    def second() -> None:
        nonlocal problem
        drawn = site.advance(1)
        power.append(drawn.total)
        machines.append(drawn.machines)
        if problem is not None:  # The site stays as the controller has left it.
            return
        message = report(site.observe(1, drawn), drawn.total, event)
        if deaf:
            message["training"][0]["listens"] = False
        try:
            answer = entry.ask(message)
            if not called:  # Every controller starts from the same normal day.
                Orders(config).update(answer, lowest_clock)
                return
            told = orders.update(answer, lowest_clock)
            if deaf:
                told = orders.without_job(0, site.training[0].order, told)
            if answer:
                site.apply(told)
        except (EntryError, ValueError) as error:
            problem = str(error)

    try:
        for _ in range(WARM_UP_SECONDS - BASELINE_SECONDS):
            second()
        assert site.building is not None
        site.building.settle(float(np.mean(machines[-60:])))  # Its water would need an hour.
        for _ in range(BASELINE_SECONDS):
            second()
        baseline = float(np.mean(power[-BASELINE_SECONDS:]))
        targets = [baseline * (1 - scenario.cut)]
        twin = site.twin()
        for each in (site, twin):
            each.fleet.clear_quality()
        called = True
        deaf = scenario.surprise == "deaf"
        ends = site.now + 60 * MINUTES
        event = {"watts": targets[0], "ends": ends}
        for i in range(60 * MINUTES):
            if i == SURPRISE_AFTER and scenario.surprise == "racks":
                for each in (site, twin):
                    each.fleet.break_servers(0, BROKEN_SERVERS)
            if i == SURPRISE_AFTER and scenario.surprise == "deeper":
                targets.append(targets[0] - DEEPER * baseline)
                event = {"watts": targets[1], "ends": ends}
            second()
            twin.advance(1)
        urgent = _slowdown(site.fleet, twin.fleet, Priority.URGENT)
        standard = _slowdown(site.fleet, twin.fleet, Priority.STANDARD)
        postponed, most = _work(site, twin, config)
        event = None
        usual_after = []
        for _ in range(60 * RECOVERY_MINUTES):
            second()
            usual_after.append(twin.advance(1).total)
    finally:
        entry.close()

    before = np.array(power[:WARM_UP_SECONDS])
    during = np.array(power[WARM_UP_SECONDS : WARM_UP_SECONDS + 60 * MINUTES])
    after = np.array(power[WARM_UP_SECONDS + 60 * MINUTES :])
    parts = np.split(during, [SURPRISE_AFTER]) if len(targets) > 1 else [during]
    held = [_held(part, target) for part, target in zip(parts, targets, strict=True)]
    worst = max(range(len(held)), key=lambda i: held[i][1] / targets[i])
    ceiling = max(_highest_mean(before, 60), _highest_mean(np.array(usual_after), 60))
    return Outcome(
        scenario=scenario,
        problem=problem,
        kept=problem is None and all(kept for kept, _ in held),
        baseline_watts=baseline,
        target_watts=targets[worst],
        highest_watts=held[worst][1],
        urgent_slowdown=urgent,
        standard_slowdown=standard,
        rebound=_highest_mean(after, 60) / ceiling,
        postponed_gpu_hours=postponed,
        most_gpu_hours=most,
    )


def _work(site: Site, twin: Site, config: SiteConfig) -> tuple[float, float]:
    """The GPU-hours that are late at the end of the event, and the most that could be."""
    late = most = 0.0
    for job, usual, kind in zip(site.training, twin.training, config.training, strict=True):
        gpus = kind.servers * kind.hardware.gpus
        late += (usual.steps - job.steps) * kind.step_seconds * gpus / 3600
        most += gpus * MINUTES / 60
    rate = tokens_per_gpu_hour()
    for priority in (Priority.URGENT, Priority.STANDARD, Priority.FLEXIBLE):
        usual_tokens = twin.fleet.quality(priority).answered_tokens
        behind = usual_tokens - site.fleet.quality(priority).answered_tokens
        late += max(0, behind) / rate
    most += twin.fleet.quality(Priority.FLEXIBLE).answered_tokens / rate
    return late, most


def play_all(
    replay: Replay,
    events: Sequence[Scenario],
    start_entry: Callable[[Json], Entry],
    threads: int = 4,
    done: Callable[[Outcome], None] = lambda _: None,
) -> list[Outcome]:
    def one(scenario: Scenario) -> Outcome:
        outcome = play(replay, scenario, start_entry)
        done(outcome)
        return outcome

    with ThreadPoolExecutor(threads) as pool:
        return list(pool.map(one, events))


def summary(name: str, outcomes: Sequence[Outcome]) -> Json:
    """What goes into the table of results."""
    return {
        "ebb_bench": VERSION,
        "entry": name,
        "score": round(float(np.mean([o.score for o in outcomes])), 1),
        "kept": sum(o.kept for o in outcomes),
        "events": len(outcomes),
        "worst_urgent_slowdown": round(max(o.urgent_slowdown for o in outcomes), 3),
        "worst_standard_slowdown": round(max(o.standard_slowdown for o in outcomes), 3),
        "worst_rebound": round(max(o.rebound for o in outcomes), 3),
        "postponed_gpu_hours": round(sum(o.postponed_gpu_hours for o in outcomes), 1),
        "each": [o.row() for o in outcomes],
    }
