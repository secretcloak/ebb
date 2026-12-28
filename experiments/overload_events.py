"""Lets every line of the test network fail next to a data center that is too large for it.

    python experiments/overload_events.py data/networks/illinois-200.json \\
        data/replays/azure-2024.ebbr data/results/hosting-capacity.csv build/overload-events.csv

It takes every place where a data center may be at least a tenth larger if it can cut 30% of its
power, and gives it that size. Then each line fails once, in the hour of the year with the highest
demand. Ten seconds later the grid asks for the cut. The power of the data center is the one of
Ebb's simulated site, at three different hours of the recorded traffic. That site draws about
2 MW, so the data center is made of many identical ones.
"""

from __future__ import annotations

import argparse
import csv
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path

import numpy as np
import numpy.typing as npt
from ebb._engine import BatteryConfig, BuildingConfig, Replay, TrainingJobConfig
from ebb.events import run_event
from ebb.hosting import Planner
from ebb.network import read
from ebb.overload import fail

CUT = 0.3
MINUTES = 60
DELAY = 10  # Seconds from the failure to the call.
TIME_TO_CUT = 60  # Seconds that a line may carry more.
TRAFFIC_HOURS = (4.0, 38.5, 79.0)

Array = npt.NDArray[np.float64]


def power_shares(path: Path) -> list[Array]:
    """Power of the site in every second after the call, as a share of the usual one."""
    replay = Replay.parse(path.read_bytes())
    job = TrainingJobConfig()
    shares = []
    for hour in TRAFFIC_HOURS:
        event = run_event(
            replay,
            replay.common_start + round(hour * 3600),
            CUT,
            MINUTES,
            0,
            training=[job, job],
            building=BuildingConfig(),
            battery=BatteryConfig(2.5e5, 2.5e5 * 900),
            plan_ahead=True,
        )
        shares.append(np.asarray(event.power[: MINUTES * 60]) / event.baseline)
    return shares


def suitable(path: Path) -> list[tuple[str, int]]:
    """Places and hours of the year at which the cut makes at least a tenth of a difference."""
    rows = list(csv.DictReader(path.open()))
    peak = rows[0]["hour"]
    sizes = {
        (row["station"], float(row["cut"])): float(row["megawatts"])
        for row in rows
        if row["hour"] == peak
    }
    names = dict.fromkeys(row["station"] for row in rows)
    return [(n, int(peak)) for n in names if sizes[n, CUT] >= 1.1 * sizes[n, 0.0]]


def fail_all(network: Path, shares: list[Array], place: tuple[str, int]) -> list[dict[str, object]]:
    name, hour = place
    region = read(network)
    station = [s.name for s in region.stations].index(name)
    planner = Planner(region, hour, region.entrance(station))
    schedule = planner.plan(CUT)
    assert schedule is not None
    without = [fail(planner, schedule, branch, np.ones(1)) for branch in planner.failures]
    rows: list[dict[str, object]] = []
    for traffic, power in zip(TRAFFIC_HOURS, shares, strict=True):
        with_ebb = [fail(planner, schedule, b, power, DELAY, every=60) for b in planner.failures]
        worst = int(np.argmax([w.highest.max() for w in without]))
        rows.append(
            {
                "station": name,
                "hour": hour,
                "traffic_hour": traffic,
                "megawatts": round(schedule.megawatts, 1),
                "failures": len(without),
                "overloads_without": sum(w.highest.max() > 1 for w in without),
                "highest_without": round(max(w.highest.max() for w in without), 3),
                "overloads_after_a_minute": sum(
                    w.highest[w.seconds >= TIME_TO_CUT].max() > 1 for w in with_ebb
                ),
                "highest_after_a_minute": round(
                    max(w.highest[w.seconds >= TIME_TO_CUT].max() for w in with_ebb), 4
                ),
                "longest_overload": max(w.seconds_above() for w in with_ebb),
                "lowest_voltage_after_a_minute": round(
                    min(w.lowest_voltage[w.seconds >= TIME_TO_CUT].min() for w in with_ebb), 3
                ),
                "all_solved": int(all(w.solved for w in [*without, *with_ebb])),
                "worst_failure": region.branch_name(without[worst].branch),
                "worst_line": region.branch_name(without[worst].line),
            }
        )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("network", type=Path)
    parser.add_argument("replay", type=Path)
    parser.add_argument("hosting", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--processes", type=int, default=4)
    args = parser.parse_args()
    shares = power_shares(args.replay)
    places = suitable(args.hosting)
    rows: list[dict[str, object]] = []
    with ProcessPoolExecutor(args.processes) as pool, args.output.open("w", newline="") as file:
        for some in pool.map(partial(fail_all, args.network, shares), places):
            writer = csv.DictWriter(file, list(some[0]), lineterminator="\n")
            if not rows:
                writer.writeheader()
            writer.writerows(some)
            file.flush()
            rows += some

    def total(name: str) -> int:
        return sum(int(str(row[name])) for row in rows)

    print(
        f"{len(places)} places, {total('failures')} failures: {total('overloads_without')} "
        f"overloads that stay without Ebb, {total('overloads_after_a_minute')} with it. "
        f"The longest one lasted {max(float(str(r['longest_overload'])) for r in rows):.0f} s."
    )


if __name__ == "__main__":
    main()
