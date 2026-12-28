"""A fast world to learn in: thousands of sites at once, one minute at a time.

It follows the same rules as the planner in the engine: which power each kind of work can give up
and what that costs, the battery, and the water that cools the building. The traffic is the recorded
one. The real test comes afterwards in the full simulator, which knows every request.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import numpy.typing as npt
import torch
from ebb._engine import (
    BatteryConfig,
    BuildingConfig,
    Demand,
    FleetConfig,
    PlanLimits,
    Planner,
    Replay,
    TrainingJobConfig,
)
from ebb.forecast import work_ahead

MINUTES = 60
WARM = 5  # Minutes before the event that set the usual power.
JOBS = 2
AHEAD = (3, 10, 20, 40)  # Minutes ahead for which the policy sees the forecast.

# The hours at which the finished controllers are compared. Nothing near them is used for learning.
TEST_HOURS = (4.0, 14.5, 26.0, 38.5, 53.0, 62.5, 79.0, 88.0, 99.5, 110.0)

# What giving up a watt costs, in GPUs. The planner takes even more for a target that is missed.
STANDARD, URGENT, MISSING = 0.010, 0.030, 0.060

FIRST = 0.1  # The share of flexible requests that save the most if they wait.


@dataclass(frozen=True)
class Traffic:
    """What the requests take in every minute of the recording, and what was expected."""

    watts: torch.Tensor  # [minute, effort 0 to 3]
    flexible_gpus: torch.Tensor
    first_tenth_saves: torch.Tensor  # Watts, if one in ten flexible requests waits.
    work: torch.Tensor
    expected: torch.Tensor  # [minute, one of AHEAD], as a multiple of the work now.


def read_demand(replay: Replay, fleet: FleetConfig) -> npt.NDArray[np.float64]:
    """What every kind of request asks for in every minute: [minute, priority, numbers]."""
    total = (replay.common_end - replay.common_start) // 60
    demand = np.zeros((total, 3, 3))
    per_minute = 60 // replay.bin_seconds
    for service in replay.services:
        first = (replay.common_start - service.start) // replay.bin_seconds
        counts = service.counts[first : first + total * per_minute].reshape(total, per_minute)
        rate = counts.sum(axis=1) / 60 * fleet.traffic_scale
        hours = (replay.common_start - service.start + 60 * np.arange(total)) // 3600
        sizes = np.array(service.mean_sizes)[hours]
        for priority, share in enumerate(service.mix):
            demand[:, priority, 0] += share * rate
            demand[:, priority, 1:] += share * rate[:, None] * sizes[:, :2]
    # The controller averages over about half a minute, so single minutes are a little smoother.
    return 0.5 * demand + 0.5 * np.concatenate([demand[:1], demand[:-1]])


def planner_of(fleet: FleetConfig) -> Planner:
    limits = PlanLimits()
    limits.standard_from = 1.0
    return Planner(fleet.hardware, limits, fleet.servers)


def read_traffic(path: Path) -> Traffic:
    replay = Replay.parse(path.read_bytes())
    fleet = FleetConfig()
    planner = planner_of(fleet)
    demand = read_demand(replay, fleet)
    total = len(demand)
    watts = np.zeros((total, 4))
    flexible, first = np.zeros(total), np.zeros(total)
    for minute in range(total):
        work = [Demand(*map(float, demand[minute, p])) for p in range(3)]
        for effort in range(4):
            plan = planner.at_effort(work, effort, fleet.servers)
            watts[minute, effort] = plan.watts / 0.985
            if effort == 0:
                flexible[minute] = plan.flexible_servers * fleet.hardware.gpus
                few = planner.at_effort(work, FIRST, fleet.servers)
                first[minute] = (plan.watts - few.watts) / 0.985
    watts = np.minimum.accumulate(watts, axis=1)
    everything = watts[:, 0] - watts[:, 1]
    first = np.clip(first, FIRST * everything, everything)
    work = demand[:, :, 2].sum(axis=1)
    expected = np.ones((total, len(AHEAD)))
    for minute in range(36 * 60, total - max(AHEAD) - 10):
        if minute % 5 == 0:
            ahead = work_ahead(replay, replay.common_start + 60 * minute, max(AHEAD) + 6)
        shift = minute % 5
        now = ahead[shift]
        expected[minute] = [ahead[min(shift + a, len(ahead) - 1)] / now for a in AHEAD]
    return Traffic(
        *(torch.tensor(x, dtype=torch.float32) for x in (watts, flexible, first, work, expected))
    )


def learning_minutes(total: int) -> torch.Tensor:
    """Starts that stay at least an hour away from every test."""
    starts = torch.arange(WARM, total - MINUTES - max(AHEAD) - 10)
    for hour in TEST_HOURS:
        starts = starts[(starts < 60 * hour - 120) | (starts > 60 * hour + 120)]
    return starts


def saved(held: torch.Tensor, everything: torch.Tensor, first: torch.Tensor) -> torch.Tensor:
    """Watts that this share of the flexible requests saves if it waits."""
    few = torch.clamp(held / FIRST, max=1)
    return first * few + (everything - first) * torch.clamp((held - FIRST) / (1 - FIRST), min=0)


def held_for(watts: torch.Tensor, everything: torch.Tensor, first: torch.Tensor) -> torch.Tensor:
    """The share that has to wait to save this much."""
    few = FIRST * torch.clamp(watts / torch.clamp(first, min=1), max=1)
    others = torch.clamp(watts - first, min=0) / torch.clamp(everything - first, min=1)
    return few + (1 - FIRST) * torch.clamp(others, max=1)


class World:
    """Many events side by side. Every step is one minute."""

    observations = 21
    settings = 3  # Shares of what is possible: battery, warmer water, waiting flexible requests.

    def __init__(self, traffic: Traffic, count: int) -> None:
        self.traffic, self.count = traffic, count
        job, building = TrainingJobConfig(), BuildingConfig()
        hardware = job.hardware
        self.gpus = job.servers * hardware.gpus
        self.job_watts = job.servers * hardware.watts(700)
        self.holding = job.servers * hardware.holding_watts
        self.save_minutes = job.save_seconds / 60
        self.speeds = torch.tensor([hardware.speed(cap) for cap in (700, 600, 500, 400)])
        fleet = FleetConfig()
        self.rated = fleet.servers * fleet.hardware.answering_high_watts + JOBS * self.job_watts
        self.each, self.losses = building.loss_share, building.fixed_loss * self.rated
        self.pumps = building.pump_share * self.rated
        self.cop, self.band = building.heat_per_watt, building.band_kelvin
        self.warmest = building.most_warmer_kelvin
        self.full = self.rated * (1 + self.each) + self.losses
        self.stored = building.water_joules_per_kelvin * self.rated
        self.unload = self.full * 60 / building.unload_seconds
        self.battery = BatteryConfig(2.5e5, 2.5e5 * 900)
        self.usable = 0.8 * self.battery.capacity_joules * self.battery.one_way_share
        self.own = self.battery.own_share * self.battery.most_watts

    def reset(self, starts: torch.Tensor, cuts: torch.Tensor) -> torch.Tensor:
        self.start, self.cut, self.minute = starts, cuts, 0
        steps = starts[:, None] + torch.arange(-WARM, 0)
        # On a normal day the servers are not packed, which takes more power.
        machines = 1.12 * self.traffic.watts[steps, 0].mean(dim=1) + JOBS * self.job_watts
        heat = machines * (1 + self.each) + self.losses
        self.target = (1 - cuts) * (heat + self.pumps + heat / self.cop + self.own)
        self.removed = heat
        self.water = self.band * heat / self.full
        self.energy = torch.full((self.count,), self.usable)
        self.paused = torch.zeros(self.count, dtype=torch.long)
        self.since = torch.full((self.count,), 60.0)
        self.warmer = torch.zeros(self.count)
        return self.observe()

    def _serving(self) -> tuple[torch.Tensor, torch.Tensor]:
        now = self.start + self.minute
        return self.traffic.watts[now], self.traffic.flexible_gpus[now]

    def allowed(self, battery: torch.Tensor) -> torch.Tensor:
        """What the machines may draw at this moment."""
        building = self.losses + self.pumps + self.removed / self.cop
        return (self.target - self.own - building + battery) / (1 + self.each)

    def observe(self) -> torch.Tensor:
        now = self.start + self.minute
        watts, flexible = self._serving()
        left = MINUTES - self.minute
        unit = self.job_watts
        slack = self.allowed(torch.zeros(())) - watts[:, 0] - JOBS * self.job_watts
        steady = watts[:, 0] + JOBS * self.job_watts
        columns = [
            torch.full((self.count,), left / MINUTES),
            slack / unit,
            (watts[:, 0] - watts[:, 1]) / unit,
            (watts[:, 1] - watts[:, 2]) / unit,
            flexible / self.gpus,
            self.traffic.first_tenth_saves[now] / unit,
            self.energy / (left * 60) / unit,
            self.energy / self.usable,
            self.water / self.band,
            self.removed / self.full,
            self.warmer / self.warmest,
            (steady * (1 + self.each) + self.losses) / self.full,
            (self.paused == 1).float(),
            (self.paused == 2).float(),
            torch.clamp(self.since / 20, max=1),
            self.cut * 2,
            *(20 * (self.traffic.expected[now, i] - 1) for i in range(len(AHEAD))),
            torch.full((self.count,), float(self.minute == 0)),
        ]
        return torch.stack(columns, dim=1)

    def step(self, paused: torch.Tensor, settings: torch.Tensor) -> torch.Tensor:
        """Live through one minute and return what it cost, in hours of a GPU."""
        newly = torch.clamp(paused - self.paused, min=0).float()
        self.since = torch.where(paused == self.paused, self.since + 1, torch.zeros(()))
        self.paused = paused
        battery = torch.minimum(settings[:, 0] * self.battery.most_watts, self.energy / 60)

        # The chillers follow the setpoint of the water, with a limited speed.
        self.warmer = settings[:, 1] * self.warmest
        wanted = torch.clamp(self.full * (self.water - self.warmer) / self.band, 0, 1.1 * self.full)
        change = torch.clamp(wanted - self.removed, -self.unload, self.unload)
        self.removed = self.removed + change

        watts, flexible = self._serving()
        running = JOBS - paused.float()
        allowed = self.allowed(battery) - paused.float() * self.holding
        held = settings[:, 2]
        everything = watts[:, 0] - watts[:, 1]
        first = self.traffic.first_tenth_saves[self.start + self.minute]
        waiting = saved(held, everything, first)
        serving = watts[:, 0] - waiting
        # Everything that is still missing is given up in the order of its price.
        missing = torch.clamp(serving + running * self.job_watts - allowed, min=0)
        used = serving + running * self.job_watts - missing
        lost = paused.float() * self.gpus + newly * self.gpus * self.save_minutes
        for i in range(3):
            most = running * self.gpus * 100
            given = torch.minimum(missing, most)
            lost = lost + given / 100 * (self.speeds[i] - self.speeds[i + 1])
            missing = missing - given
        more = torch.minimum(missing, everything - waiting)
        held = torch.where(more > 0, held_for(waiting + more, everything, first), held)
        missing = missing - more
        lost = lost + held * flexible
        for low, price in ((1, STANDARD), (2, URGENT)):
            given = torch.minimum(missing, watts[:, low] - watts[:, low + 1])
            lost = lost + price * given
            missing = missing - given
        lost = lost + MISSING * missing
        used = used + missing

        # The battery gives only what is needed.
        spare = torch.clamp(allowed - (serving + running * self.job_watts), min=0)
        battery = torch.clamp(battery - spare * (1 + self.each), min=0)
        self.energy = self.energy - 60 * battery
        heat = (used + paused.float() * self.holding) * (1 + self.each) + self.losses
        self.water = self.water + (heat - self.removed) * 60 / self.stored
        self.minute += 1
        return lost / 60
