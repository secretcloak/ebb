"""Lets two careless controllers propose what they like. Is the limit still kept?

    python experiments/learning/careless.py data/replays/azure-2024.ebbr

One proposes anything at random. The other one never lets anything wait: all jobs run, no request
is held back, and the battery gives all it has.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from ebb._engine import (
    BatteryConfig,
    BuildingConfig,
    Course,
    Replay,
    SiteController,
    TrainingJobConfig,
)
from ebb.events import run_event

CUTS = (0.2, 0.35, 0.5)
HOURS = (4.0, 38.5, 79.0)
BATTERY = (2.5e5, 2.5e5 * 900)
WARMER = 4.0


class Careless:
    def __init__(self, seed: int, random: bool) -> None:
        self.numbers = np.random.default_rng(seed)
        self.random = random
        self.taken = self.asked = 0

    def __call__(self, controller: SiteController, minute: int) -> None:
        course = Course()
        course.found = True
        course.machines = 1e12
        if self.random:
            course.paused = int(self.numbers.integers(0, 3))
            course.battery_watts = self.numbers.random() * BATTERY[0]
            course.warmer_kelvin = self.numbers.random() * WARMER
            course.serving_effort = self.numbers.random()
        else:
            course.battery_watts, course.warmer_kelvin = BATTERY[0], WARMER
        self.asked += 1
        self.taken += controller.propose(course, 90)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()
    replay = Replay.parse(args.replay.read_bytes())

    def one(case: tuple[float, float, bool]) -> str:
        cut, hour, random = case
        adviser = Careless(round(hour * 10), random)
        result = run_event(
            replay,
            replay.common_start + round(hour * 3600),
            cut,
            60,
            0,
            training=[TrainingJobConfig(), TrainingJobConfig()],
            building=BuildingConfig(),
            battery=BatteryConfig(*BATTERY),
            plan_ahead=True,
            adviser=adviser,
        )
        return (
            f"| {cut:.0%} | {hour:g} | {'random' if random else 'greedy'} "
            f"| {'yes' if result.kept else 'NO'} "
            f"| {result.highest_interval / result.target - 1:+.2%} "
            f"| {adviser.taken} of {adviser.asked} | {result.urgent_total:.2f}x |"
        )

    print("| Cut | Hour | Proposals | Kept | Highest 5 minutes | Taken | Urgent |")
    print("| ---: | ---: | --- | --- | ---: | ---: | ---: |")
    cases = [(cut, hour, random) for cut in CUTS for hour in HOURS for random in (True, False)]
    with ThreadPoolExecutor(args.threads) as pool:
        for line in pool.map(one, cases):
            print(line, flush=True)


if __name__ == "__main__":
    main()
