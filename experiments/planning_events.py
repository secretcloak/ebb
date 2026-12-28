"""Compares the controller that plans ahead with the simple one.

    python experiments/planning_events.py data/replays/azure-2024.ebbr build/planning-events.csv

1,000 GPUs answer recorded traffic and 1,024 train, with power losses, cooling and a battery of
250 kW for 15 minutes. Every cut is for the whole site, lasts an hour and is asked for at ten hours
of five days. Both controllers get exactly the same events.

What an event costs is counted in GPU-hours: the time that training jobs are behind, for all of
their GPUs, and the time that waiting requests would have used.
"""

from __future__ import annotations

import argparse
import csv
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from ebb._engine import BatteryConfig, BuildingConfig, Replay, TrainingJobConfig
from ebb.events import EventResult, run_event

CUTS = (0.1, 0.2, 0.3, 0.4, 0.5)
HOURS = (4.0, 14.5, 26.0, 38.5, 53.0, 62.5, 79.0, 88.0, 99.5, 110.0)
MINUTES = 60
RECOVERY = 90
GPUS = 512  # Of each job.


def run(replay: Replay, plan: bool, cut: float, hour: float) -> EventResult:
    job = TrainingJobConfig()
    return run_event(
        replay,
        replay.common_start + round(hour * 3600),
        cut,
        MINUTES,
        RECOVERY,
        training=[job, job],
        building=BuildingConfig(),
        battery=BatteryConfig(2.5e5, 2.5e5 * 900),
        plan_ahead=plan,
    )


def row(plan: bool, cut: float, hour: float, r: EventResult) -> dict[str, object]:
    training = GPUS * sum(r.training_delay) / 3600
    waiting = r.waiting_gpu_seconds / 3600
    return {
        "plan": int(plan),
        "cut": cut,
        "hour": hour,
        "baseline": round(r.baseline),
        "target": round(r.target),
        "kept": int(r.kept),
        "reached_after": r.reached_after or "",
        "highest_interval": round(r.highest_interval),
        "average": round(r.average),
        "training_gpu_hours": round(training, 1),
        "waiting_gpu_hours": round(waiting, 1),
        "postponed_gpu_hours": round(training + waiting, 1),
        "urgent_total": round(r.urgent_total, 3),
        "standard_total": round(r.standard_total, 3),
        "battery_kwh": round(-float(np.minimum(r.battery[: MINUTES * 60], 0).sum()) / 3.6e6, 1),
        "peak_before": round(r.highest_minute_before),
        "peak_after": round(r.highest_minute_after),
        "twin_peak_after": round(r.highest_minute_after_twin),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()
    replay = Replay.parse(args.replay.read_bytes())
    cases = [(plan, cut, hour) for cut in CUTS for plan in (False, True) for hour in HOURS]
    with ThreadPoolExecutor(args.threads) as pool:
        rows = list(pool.map(lambda case: row(*case, run(replay, *case)), cases))
    with args.output.open("w", newline="") as file:
        writer = csv.DictWriter(file, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    print("| Cut | Controller | Kept | Postponed, on average | Urgent, worst | Standard, worst |")
    print("| ---: | --- | ---: | ---: | ---: | ---: |")
    for cut in CUTS:
        for plan in (False, True):
            group = [r for r in rows if r["cut"] == cut and r["plan"] == int(plan)]

            def numbers(name: str, of: list[dict[str, object]] = group) -> list[float]:
                return [float(str(r[name])) for r in of]

            print(
                f"| {cut:.0%} | {'plans ahead' if plan else 'simple'} "
                f"| {sum(numbers('kept')):.0f} of {len(group)} "
                f"| {np.mean(numbers('postponed_gpu_hours')):.0f} GPU-hours "
                f"| {max(numbers('urgent_total')):.2f}x | {max(numbers('standard_total')):.2f}x |"
            )


if __name__ == "__main__":
    main()
