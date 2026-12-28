"""The events of the benchmark. They never change within a version."""

from __future__ import annotations

from dataclasses import dataclass

from ebb._engine import (
    BatteryConfig,
    BuildingConfig,
    FleetConfig,
    SiteConfig,
    TrainingJobConfig,
)

# Hours into the recording. None of them was used to develop Ebb's controllers.
HOURS = (9.0, 31.5, 57.0, 82.5, 105.0)
MINUTES = 60
RECOVERY_MINUTES = 30
SURPRISE_AFTER = 20 * 60  # Seconds after the start of the event.
BROKEN_SERVERS = 25  # A tenth of those that answer requests.
DEEPER = 0.1  # Of the usual power, on top of the first cut.

# Every site answers the same traffic with 1,000 GPUs, and has a building that needs cooling.
SITES = {
    "answers": "1,000 GPUs that answer requests",
    "trains": "the same, and 1,024 GPUs that train in two jobs",
    "battery": "the same, and a battery of 250 kW for 15 minutes",
}
CUTS = {
    "answers": (0.05, 0.10, 0.15),
    "trains": (0.15, 0.30, 0.45),
    "battery": (0.15, 0.30, 0.45),
}
SURPRISES = {
    "racks": "a tenth of the servers that answer requests break",
    "deeper": "the grid asks for a tenth more",
    "deaf": "one training job does nothing that it is told",
}


@dataclass(frozen=True)
class Scenario:
    site: str
    cut: float  # As a share of the average power of the five minutes before.
    hour: float
    surprise: str | None = None

    @property
    def name(self) -> str:
        parts = [self.site, f"{self.cut:.0%}", f"hour {self.hour:g}", self.surprise]
        return ", ".join(part for part in parts if part)

    @property
    def seed(self) -> int:
        """Of the requests. Different from every seed in the experiments of this repository."""
        return 1000 + round(10 * self.hour)

    def config(self) -> SiteConfig:
        fleet = FleetConfig()
        fleet.seed = self.seed
        jobs = [] if self.site == "answers" else [TrainingJobConfig(), TrainingJobConfig()]
        battery = BatteryConfig(2.5e5, 2.5e5 * 900) if self.site == "battery" else None
        return SiteConfig(fleet, jobs, BuildingConfig(), battery)


def scenarios(quick: bool = False) -> list[Scenario]:
    """All events, or six of them to try something."""
    plain = [Scenario(s, cut, hour) for s, cuts in CUTS.items() for cut in cuts for hour in HOURS]
    surprises = [Scenario("battery", 0.30, hour, what) for what in SURPRISES for hour in HOURS[1:4]]
    if quick:
        return [Scenario(s, cuts[1], HOURS[1]) for s, cuts in CUTS.items()] + surprises[::3]
    return plain + surprises
