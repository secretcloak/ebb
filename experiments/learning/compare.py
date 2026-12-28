"""Compares the learned controller with the planner and the simple one in the full simulator.

    python experiments/learning/compare.py data/replays/azure-2024.ebbr build/learned.pt \
        build/learned-events.csv

The events are those of planning_events.py, at hours that were never used for learning. All three
controllers keep the same limit with the same safety rules. They differ in what they give up for it.
"""

from __future__ import annotations

import argparse
import csv
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import torch
from ebb._engine import (
    BatteryConfig,
    BuildingConfig,
    Course,
    Replay,
    SiteController,
    TrainingJobConfig,
)
from ebb.events import run_event
from ebb.forecast import work_ahead
from learn import Policy
from world import AHEAD, MINUTES, TEST_HOURS, World

CUTS = (0.1, 0.2, 0.3, 0.4, 0.5)
WAYS = ("simple", "plan", "forecast", "learned")
BATTERY = BatteryConfig(2.5e5, 2.5e5 * 900)


class Learned:
    """Turns what the controller knows into what the policy has learned to read, and back."""

    def __init__(
        self, policy: Policy, world: World, replay: Replay, start: int, cut: float
    ) -> None:
        self._policy, self._world, self._replay = policy, world, replay
        self._start, self._cut = start, cut
        self._since, self._paused = 60, 0
        self.taken = 0

    def __call__(self, controller: SiteController, minute: int) -> None:
        outlook, world = controller.outlook(), self._world
        ahead = np.ones(MINUTES)
        if self._start - self._replay.common_start >= 36 * 3600:
            step = minute % 5
            ahead = work_ahead(self._replay, self._start + 60 * (minute - step), MINUTES)
            ahead = ahead[step:] / ahead[step]
        watts = outlook.serving[0].watts
        removed = max(0.0, outlook.cooling - outlook.building_scale * world.pumps)
        removed *= world.cop / outlook.building_scale
        building = world.losses + world.pumps + removed / world.cop
        allowed = (outlook.target - world.own - building) / (1 + world.each)
        steady = watts[0] + 2 * world.job_watts
        left, unit = MINUTES - minute, world.job_watts
        warmer = outlook.water_kelvin - world.band * removed / world.full
        self._since = self._since + 1 if outlook.paused == self._paused else 0
        self._paused = outlook.paused
        seen = [
            left / MINUTES,
            (allowed - steady) / unit,
            (watts[0] - watts[1]) / unit,
            (watts[1] - watts[2]) / unit,
            outlook.serving[0].flexible_gpus / world.gpus,
            outlook.serving[0].first_tenth_saves / unit,
            outlook.battery_joules / (left * 60) / unit,
            outlook.battery_joules / world.usable,
            outlook.water_kelvin / world.band,
            removed / world.full,
            warmer / world.warmest,
            (steady * (1 + world.each) + world.losses) / world.full,
            float(outlook.paused == 1),
            float(outlook.paused == 2),
            min(self._since / 20, 1.0),
            self._cut * 2,
            *(20 * (ahead[a] - 1) for a in AHEAD),
            float(minute == 0),
        ]
        with torch.no_grad():
            paused, settings = self._policy.best(torch.tensor([seen], dtype=torch.float32))
        battery, warm, held = settings[0].tolist()
        course = Course()
        course.found = True
        course.paused = int(paused[0])
        course.battery_watts = min(battery * BATTERY.most_watts, outlook.battery_joules / 60)
        course.warmer_kelvin = warm * world.warmest
        course.serving_effort = held
        course.machines = 1e12  # Whatever the limit allows.
        self.taken += controller.propose(course, 90)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("policy", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--ways", nargs="+", choices=WAYS, default=WAYS)
    args = parser.parse_args()
    torch.set_num_threads(1)
    replay = Replay.parse(args.replay.read_bytes())
    policy = Policy()
    policy.load_state_dict(torch.load(args.policy))
    world = World(None, 1)

    def run(case: tuple[float, str, float]) -> dict[str, object]:
        cut, way, hour = case
        start = replay.common_start + round(hour * 3600)
        job = TrainingJobConfig()
        learned = Learned(policy, world, replay, start, cut) if way == "learned" else None
        known = way == "forecast" and hour >= 36
        r = run_event(
            replay,
            start,
            cut,
            MINUTES,
            0,
            training=[job, job],
            building=BuildingConfig(),
            battery=BATTERY,
            plan_ahead=way != "simple",
            traffic=work_ahead(replay, start, MINUTES).tolist() if known else (),
            adviser=learned,
        )
        training = world.gpus * sum(r.training_delay) / 3600
        waiting = r.waiting_gpu_seconds / 3600
        return {
            "way": way,
            "cut": cut,
            "hour": hour,
            "kept": int(r.kept),
            "highest_interval": round(r.highest_interval),
            "target": round(r.target),
            "training_gpu_hours": round(training, 1),
            "waiting_gpu_hours": round(waiting, 1),
            "postponed_gpu_hours": round(training + waiting, 1),
            "urgent_total": round(r.urgent_total, 3),
            "standard_total": round(r.standard_total, 3),
            "taken": learned.taken if learned else "",
        }

    cases = [(cut, way, hour) for cut in CUTS for way in args.ways for hour in TEST_HOURS]
    with ThreadPoolExecutor(args.threads) as pool:
        rows = list(pool.map(run, cases))
    with args.output.open("w", newline="") as file:
        writer = csv.DictWriter(file, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    print("| Cut | Controller | Kept | Postponed, on average | Urgent, worst | Standard, worst |")
    print("| ---: | --- | ---: | ---: | ---: | ---: |")
    for cut in CUTS:
        for way in args.ways:
            group = [r for r in rows if r["cut"] == cut and r["way"] == way]

            def numbers(name: str, of: list[dict[str, object]] = group) -> list[float]:
                return [float(str(r[name])) for r in of]

            print(
                f"| {cut:.0%} | {way} | {sum(numbers('kept')):.0f} of {len(group)} "
                f"| {np.mean(numbers('postponed_gpu_hours')):.0f} GPU-hours "
                f"| {max(numbers('urgent_total')):.2f}x | {max(numbers('standard_total')):.2f}x |"
            )


if __name__ == "__main__":
    main()
