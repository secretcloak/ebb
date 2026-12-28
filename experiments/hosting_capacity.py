"""How large a data center can each substation carry, and how much larger if it can cut its power?

    pip install -e ".[network]"
    python experiments/hosting_capacity.py data/networks/illinois-200.json build/hosting.csv

For every substation of the test network, and for the hour of the year with the most load and one in
the middle, it looks for the largest data center with which any line may fail. Whoever can cut 30%
can also cut less, so more flexibility never counts as worse.
"""

from __future__ import annotations

import argparse
import csv
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path

import numpy as np
from ebb.hosting import Planner
from ebb.network import read

CUTS = (0.0, 0.1, 0.2, 0.3)


def largest(path: Path, case: tuple[int, int]) -> list[dict[str, object]]:
    region = read(path)
    station, hour = case
    planner = Planner(region, hour, region.entrance(station))
    rows: list[dict[str, object]] = []
    best = None
    for cut in CUTS:
        found = planner.plan(cut)
        if found is not None and (best is None or found.megawatts > best.megawatts):
            best = found
        assert best is not None
        rows.append(
            {
                "station": region.stations[station].name,
                "kilovolts": round(region.kilovolts[planner.bus]),
                "hour": hour,
                "cut": cut,
                "megawatts": round(best.megawatts, 1),
                "uses_cut": best.cut,
                "highest_at_first": round(best.highest_at_first, 3),
                "highest_after_cut": round(best.highest_after_cut, 3),
                "lowest_voltage": round(best.lowest_voltage, 3),
            }
        )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("network", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--processes", type=int, default=4)
    args = parser.parse_args()
    region = read(args.network)
    order = np.argsort(region.area_load.sum(axis=1))
    hours = (int(order[-1]), int(order[len(order) // 2]))
    cases = [(station, hour) for hour in hours for station in range(len(region.stations))]
    rows: list[dict[str, object]] = []
    with ProcessPoolExecutor(args.processes) as pool, args.output.open("w", newline="") as file:
        for some in pool.map(partial(largest, args.network), cases):
            writer = csv.DictWriter(file, list(some[0]), lineterminator="\n")
            if not rows:
                writer.writeheader()
            writer.writerows(some)
            file.flush()
            rows += some

    sizes = np.array([float(str(row["megawatts"])) for row in rows])
    # The smaller one of the two hours counts.
    sizes = sizes.reshape(len(hours), len(region.stations), len(CUTS)).min(axis=0)
    more = sizes / sizes[:, :1] - 1
    print("| Can cut | Typical size | All places | Gain, typical | At least 10% more |")
    print("| ---: | ---: | ---: | ---: | ---: |")
    for i, cut in enumerate(CUTS):
        print(
            f"| {cut:.0%} | {np.median(sizes[:, i]):.0f} MW | {sizes[:, i].sum():.0f} MW "
            f"| {np.median(more[:, i]):.0%} "
            f"| {np.count_nonzero(more[:, i] >= 0.1)} of {len(more)} |"
        )


if __name__ == "__main__":
    main()
