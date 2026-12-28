"""Records the power of the simulated fleet without any event, for all five days of traffic.

    python experiments/usual_power.py data/replays/azure-2024.ebbr data/twin/usual-power.csv

Baselines are worked out from it. It takes a few minutes.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from ebb._engine import Fleet, FleetConfig, Replay
from ebb.events import WARM_UP_SECONDS
from ebb.forecast import STEP

PART = 4 * 3600


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()
    replay = Replay.parse(args.replay.read_bytes())
    first = replay.common_start + 3600
    last = replay.common_end - STEP

    def run(start: int) -> list[float]:
        fleet = Fleet(FleetConfig(), replay, start - WARM_UP_SECONDS)
        fleet.advance(WARM_UP_SECONDS)
        return [fleet.advance(STEP) for _ in range((min(PART, last - start)) // STEP)]

    with ThreadPoolExecutor(args.threads) as pool:
        watts = np.concatenate(list(pool.map(run, range(first, last, PART))))
    rows = [f"{first + STEP * i},{w:.0f}" for i, w in enumerate(watts)]
    args.output.write_text("\n".join(["unix_time,watts", *rows]) + "\n")
    print(f"{len(watts)} steps, {watts.min() / 1e3:.0f} to {watts.max() / 1e3:.0f} kW")


if __name__ == "__main__":
    main()
