"""Records the lowest power that the simulated fleet can hold, for all five days of traffic.

    python experiments/deepest_cut.py data/replays/azure-2024.ebbr data/twin/deepest-cut.csv

This is the digital twin's job in operation: replay the traffic that has just passed, and see what
could have been promised. It takes a few minutes.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from ebb._engine import Replay
from ebb.events import WARM_UP_SECONDS, hold_lowest
from ebb.forecast import STEP

PART = 4 * 3600


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()
    replay = Replay.parse(args.replay.read_bytes())
    first = replay.common_start + 3600  # The fleet needs traffic to warm up on.
    last = replay.common_end - STEP
    starts = range(first, last, PART)
    assert first - WARM_UP_SECONDS >= replay.common_start

    def run(start: int) -> np.ndarray:
        return hold_lowest(replay, start, min(PART, last - start), STEP)

    with ThreadPoolExecutor(args.threads) as pool:
        watts = np.concatenate(list(pool.map(run, starts)))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    rows = [f"{first + STEP * i},{w:.0f}" for i, w in enumerate(watts)]
    args.output.write_text("\n".join(["unix_time,watts", *rows]) + "\n")
    print(
        f"{args.output}: {len(watts)} steps, {watts.min() / 1e3:.0f} to {watts.max() / 1e3:.0f} kW"
    )


if __name__ == "__main__":
    main()
