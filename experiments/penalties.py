"""What a site promises if it only wants to earn the most, at different penalties.

    python experiments/penalties.py data/replays/azure-2024.ebbr data/twin/deepest-cut.csv \\
        build/penalties.csv

Every hour of the recorded week a fleet of 1,000 GPUs promises a cut for the hour after the next
one. It gets one unit of money for every watt that it promises, and pays the penalty for every watt
that is missing in the worst five minutes. It knows how good its forecasts were so far, and picks
the promise that would have earned the most with them. It may not promise more than the largest cut
that it could have shown in a test before.
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

import numpy as np
from ebb._engine import FleetConfig, Replay
from ebb.forecast import STEP, recorded_load
from ebb.market import best_cut
from ebb.promise import HOUR, PowerModel, PromiseEngine, Service

PENALTIES = (0.0, 0.5, 1.0, 1.25, 1.5, 2.0, 3.0, 5.0, 10.0, 20.0, 50.0)
LEARN = 24  # Hours before the first promise.
SECONDS = HOUR


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("held", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    replay = Replay.parse(args.replay.read_bytes())
    held = np.loadtxt(args.held, delimiter=",", skiprows=1)
    first, last = int(held[0, 0]), int(held[0, 0]) + STEP * len(held)
    services = [Service(s.mix, recorded_load(s, replay.bin_seconds)) for s in replay.services]
    model = PowerModel(FleetConfig())
    engine = PromiseEngine(model, services, held[:, 1], first)
    usual, _ = model.watts([Service(s.mix, s.load.between(first, last)) for s in services])

    def possible(start: int) -> float:
        """The cut that the fleet could hold for the whole window."""
        step = (start - first) // STEP
        return float(usual[step : step + SECONDS // STEP].mean()) - engine.lowest_level(
            start, SECONDS
        )

    rows: list[dict[str, object]] = []
    begin = max(engine.first_forecast(), first)
    for now in range(begin + LEARN * HOUR, last - HOUR - SECONDS + 1, HOUR):
        scores = engine.scores(now, SECONDS)
        expected, lowest = engine.expect(now, SECONDS // STEP)
        mean, level = float(expected.mean()), float(lowest.max())
        shown = max(possible(start) for start in range(begin, now - SECONDS + 1, HOUR))
        real = possible(now + HOUR)
        for penalty in PENALTIES:
            cut = min(shown, best_cut([mean - s * level for s in scores], penalty))
            if penalty <= 1:  # Every promised watt earns something, whatever happens.
                cut = shown
            rows.append(
                {
                    "start": now + HOUR,
                    "penalty": penalty,
                    "promised": round(cut),
                    "possible": round(real),
                    "kept": int(cut <= real),
                    "missing": round(max(0.0, cut - real)),
                }
            )
    with args.output.open("w", newline="") as file:
        writer = csv.DictWriter(file, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    print("| Penalty | Promised | Delivered | Kept |")
    print("| ---: | ---: | ---: | ---: |")
    for penalty in PENALTIES:
        some = [r for r in rows if r["penalty"] == penalty]
        promised = float(np.mean([float(str(r["promised"])) for r in some]))
        missing = float(np.mean([float(str(r["missing"])) for r in some]))
        kept = float(np.mean([int(str(r["kept"])) for r in some]))
        print(
            f"| {penalty:g} times the pay | {promised / 1e3:.0f} kW "
            f"| {1 - missing / promised:.0%} | {kept:.0%} |"
        )
    print(f"\n{len(rows) // len(PENALTIES)} promises")


if __name__ == "__main__":
    main()
