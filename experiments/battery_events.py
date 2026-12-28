"""Measures what a battery adds to grid events.

    python experiments/battery_events.py data/replays/azure-2024.ebbr build/battery-events.csv

1,000 GPUs answer recorded traffic and 512 train, with power losses and cooling. Every cut is for
the whole site, lasts an hour and is asked for at ten hours of five days, without a battery and with
two sizes of one that can give all of its power for 15 minutes.
"""

from __future__ import annotations

import argparse
import csv
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from ebb._engine import BatteryConfig, BuildingConfig, Replay, TrainingJobConfig
from ebb.events import EventResult, run_event

CUTS = (0.2, 0.3, 0.4, 0.5)
HOURS = (4.0, 14.5, 26.0, 38.5, 53.0, 62.5, 79.0, 88.0, 99.5, 110.0)
SIZES = (0, 250, 500)  # In kilowatts.
MINUTES = 60
RECOVERY = 90


def run(replay: Replay, size: int, cut: float, hour: float) -> EventResult:
    job = TrainingJobConfig()
    job.servers = 32
    return run_event(
        replay,
        replay.common_start + round(hour * 3600),
        cut,
        MINUTES,
        RECOVERY,
        training=[job, job],
        building=BuildingConfig(),
        battery=BatteryConfig(size * 1e3, size * 1e3 * 900) if size else None,
    )


def row(size: int, cut: float, hour: float, r: EventResult) -> dict[str, object]:
    event = r.power[: MINUTES * 60]
    given = -np.minimum(r.battery[: MINUTES * 60], 0)
    return {
        "battery_kw": size,
        "cut": cut,
        "hour": hour,
        "baseline": round(r.baseline),
        "target": round(r.target),
        "kept": int(r.kept),
        "reached_after": r.reached_after or "",
        "highest_interval": round(r.highest_interval),
        "seconds_over": int(np.count_nonzero(event > r.target)),
        "given_kwh": round(float(given.sum()) / 3.6e6, 2),
        "given_first_minute_kwh": round(float(given[:60].sum()) / 3.6e6, 2),
        "urgent_total": round(r.urgent_total, 3),
        "standard_total": round(r.standard_total, 3),
        "training_delay": round(sum(r.training_delay)),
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
    cases = [(size, cut, hour) for cut in CUTS for size in SIZES for hour in HOURS]
    with ThreadPoolExecutor(args.threads) as pool:
        rows = list(pool.map(lambda case: row(*case, run(replay, *case)), cases))
    with args.output.open("w", newline="") as file:
        writer = csv.DictWriter(file, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    print("| Cut | Battery | Kept | Reached after | Seconds above | Given | Urgent, worst |")
    print("| ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for cut in CUTS:
        for size in SIZES:
            group = [r for r in rows if r["cut"] == cut and r["battery_kw"] == size]

            def numbers(name: str, of: list[dict[str, object]] = group) -> list[float]:
                return [float(str(r[name])) for r in of if r[name] != ""]

            print(
                f"| {cut:.0%} | {size} kW | {sum(numbers('kept')):.0f} of {len(group)} "
                f"| {np.median(numbers('reached_after')):.0f} s, at most "
                f"{max(numbers('reached_after')):.0f} s "
                f"| {np.median(numbers('seconds_over')):.0f}, at most "
                f"{max(numbers('seconds_over')):.0f} "
                f"| {max(numbers('given_kwh')):.1f} kWh | {max(numbers('urgent_total')):.2f}x |"
            )


if __name__ == "__main__":
    main()
