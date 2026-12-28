"""Measures grid events at a site that answers requests and trains models at the same time.

    python experiments/training_events.py data/replays/azure-2024.ebbr data/results/training-events.csv

1,000 GPUs answer recorded traffic, and two training jobs with 256 GPUs each run beside them. Every
cut is for the whole site, lasts an hour, and is asked for at ten hours of five days. ``ebb`` may slow
or pause training. ``requests`` leaves it alone, so that requests have to give up all of the power.
"""

from __future__ import annotations

import argparse
import csv
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ebb._engine import Replay, TrainingJobConfig
from ebb.events import EventResult, run_event

# Hours into the recording: two in each day, at different times of day.
HOURS = (4.0, 14.5, 26.0, 38.5, 53.0, 62.5, 79.0, 88.0, 99.5, 110.0)
CUTS = (0.1, 0.2, 0.3, 0.4, 0.5)
MINUTES = 60
RECOVERY = 30


def job() -> TrainingJobConfig:
    config = TrainingJobConfig()
    config.servers = 32
    return config


def row(way: str, cut: float, hour: float, target: float, r: EventResult) -> dict[str, object]:
    return {
        "way": way,
        "cut": cut,
        "hour": hour,
        "target": round(target),
        "kept": int(r.kept),
        "reached_after": r.reached_after or "",
        "shortfall": round(r.shortfall),
        "urgent_total": round(r.urgent_total, 3),
        "standard_total": round(r.standard_total, 3),
        "held": r.held,
        "peak_before": round(r.highest_minute_before),
        "peak_after": round(r.highest_minute_after),
        "twin_peak_after": round(r.highest_minute_after_twin),
        "training_delay": round(max(r.training_delay, default=0)),
        "repeated_steps": sum(r.repeated_steps),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()
    replay = Replay.parse(args.replay.read_bytes())
    jobs = [job(), job()]
    training_watts = sum(j.servers * j.hardware.training_watts for j in jobs)

    def run(case: tuple[float, float]) -> list[dict[str, object]]:
        cut, hour = case
        start = replay.common_start + round(hour * 3600)
        ebb = run_event(replay, start, cut, MINUTES, RECOVERY, training=jobs)
        left = ebb.target - training_watts
        alone = run_event(replay, start, None, MINUTES, RECOVERY, watts=left)
        return [
            row("ebb", cut, hour, ebb.target, ebb),
            row("requests", cut, hour, ebb.target, alone),
        ]

    cases = [(cut, hour) for cut in CUTS for hour in HOURS]
    with ThreadPoolExecutor(args.threads) as pool:
        rows = [r for pair in pool.map(run, cases) for r in pair]
    with args.output.open("w", newline="") as file:
        writer = csv.DictWriter(file, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    print("| Cut | Way | Kept | Urgent, worst | Standard, worst | Training behind by |")
    print("| ---: | --- | ---: | ---: | ---: | ---: |")
    for cut in CUTS:
        for way in ("ebb", "requests"):
            group = [r for r in rows if r["cut"] == cut and r["way"] == way]
            delays = [float(str(r["training_delay"])) / 60 for r in group]
            print(
                f"| {cut:.0%} | {way} | {sum(int(str(r['kept'])) for r in group)} of {len(group)} "
                f"| {max(float(str(r['urgent_total'])) for r in group):.2f}x "
                f"| {max(float(str(r['standard_total'])) for r in group):.2f}x "
                f"| {min(delays):.0f} to {max(delays):.0f} min |"
            )


if __name__ == "__main__":
    main()
