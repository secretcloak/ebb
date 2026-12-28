"""Measures grid events whose limit counts for power losses and cooling too.

    python experiments/cooling_events.py data/replays/azure-2024.ebbr build/cooling-events.csv

1,000 GPUs answer recorded traffic and 512 train. Every cut is for the whole site, lasts an hour and
is asked for at ten hours of five days. Three controllers get the same events:

- ``ebb`` reckons with the delay of the cooling, and lets its water get a little warmer.
- ``steady`` does the same, but keeps the water as cold as always.
- ``fixed`` assumes that losses and cooling always take the same share of the power.
"""

from __future__ import annotations

import argparse
import csv
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from ebb._engine import BuildingConfig, FleetConfig, Replay, SiteConfig, TrainingJobConfig
from ebb.events import EventResult, run_event

CUTS = (0.1, 0.2, 0.3, 0.4)
HOURS = (4.0, 14.5, 26.0, 38.5, 53.0, 62.5, 79.0, 88.0, 99.5, 110.0)
MINUTES = 60
RECOVERY = 90
WAYS = ("ebb", "steady", "fixed")


def run(replay: Replay, way: str, cut: float, hour: float) -> EventResult:
    job = TrainingJobConfig()
    job.servers = 32
    building = BuildingConfig()
    if way == "steady":
        building.most_warmer_kelvin = 0
    start = replay.common_start + round(hour * 3600)
    believed = SiteConfig(FleetConfig(), [job, job]) if way == "fixed" else None
    return run_event(
        replay,
        start,
        cut,
        MINUTES,
        RECOVERY,
        training=[job, job],
        building=building,
        believed=believed,
    )


def row(way: str, cut: float, hour: float, r: EventResult) -> dict[str, object]:
    event = r.power[: MINUTES * 60]
    over = np.maximum(event[60:] - r.target, 0)
    return {
        "way": way,
        "cut": cut,
        "hour": hour,
        "baseline": round(r.baseline),
        "target": round(r.target),
        "kept": int(r.kept),
        "reached_after": r.reached_after or "",
        "highest_interval": round(r.highest_interval),
        "average": round(r.average),
        "seconds_over": int(np.count_nonzero(over > 0)),
        "machines_first_10_min": round(float(r.machines[60:600].mean())),
        "machines_last_10_min": round(float(r.machines[MINUTES * 60 - 600 : MINUTES * 60].mean())),
        "shortfall": round(r.shortfall),
        "urgent_total": round(r.urgent_total, 3),
        "standard_total": round(r.standard_total, 3),
        "training_delay": round(max(r.training_delay)),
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
    cases = [(way, cut, hour) for cut in CUTS for way in WAYS for hour in HOURS]
    with ThreadPoolExecutor(args.threads) as pool:
        rows = list(pool.map(lambda case: row(*case, run(replay, *case)), cases))
    with args.output.open("w", newline="") as file:
        writer = csv.DictWriter(file, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    print("| Cut | Way | Kept | Highest five minutes | Urgent, worst | Training behind by |")
    print("| ---: | --- | ---: | ---: | ---: | ---: |")
    for cut in CUTS:
        for way in WAYS:
            group = [r for r in rows if r["cut"] == cut and r["way"] == way]

            def numbers(name: str, of: list[dict[str, object]] = group) -> list[float]:
                return [float(str(r[name])) for r in of]

            highest = max(
                h / t for h, t in zip(numbers("highest_interval"), numbers("target"), strict=True)
            )
            delays = [seconds / 60 for seconds in numbers("training_delay")]
            print(
                f"| {cut:.0%} | {way} | {sum(numbers('kept')):.0f} of {len(group)} "
                f"| {highest:.1%} | {max(numbers('urgent_total')):.2f}x "
                f"| {min(delays):.0f} to {max(delays):.0f} min |"
            )


if __name__ == "__main__":
    main()
