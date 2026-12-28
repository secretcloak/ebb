"""Makes a promise at every full hour of real traffic, and checks it against what was possible.

python experiments/promises.py data/replays/azure-2024.ebbr data/twin/deepest-cut.csv
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
from ebb._engine import FleetConfig, Replay
from ebb.forecast import STEP, recorded_load
from ebb.promise import HOUR, PowerModel, PromiseEngine, Service, windows_needed

CONFIDENCES = (0.5, 0.6, 0.7, 0.8, 0.9, 0.95)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("held", type=Path)
    parser.add_argument("--confidence", type=float, default=0.95)
    args = parser.parse_args()
    replay = Replay.parse(args.replay.read_bytes())
    held = np.loadtxt(args.held, delimiter=",", skiprows=1)
    held_start = int(held[0, 0])
    held_end = held_start + STEP * len(held)
    services = [Service(s.mix, recorded_load(s, replay.bin_seconds)) for s in replay.services]
    model = PowerModel(FleetConfig())
    engine = PromiseEngine(model, services, held[:, 1], held_start)
    recorded = [Service(s.mix, s.load.between(held_start, held_end)) for s in services]
    usual, _ = model.watts(recorded)

    print("| Window | Promises | Kept | Kept without the margin | Average cut | Share of perfect |")
    print("| ---: " * 6 + "|")
    for minutes in (30, 60, 120, 240):
        seconds = 60 * minutes
        rows = []
        for now in range(engine.first_forecast(), held_end - HOUR - seconds + 1, HOUR):
            if len(engine.scores(now, seconds)) < windows_needed(args.confidence):
                continue
            promise = engine.promise(now, seconds, args.confidence)
            if promise is None:
                rows.append((np.nan, np.nan, 0.0, 0.0, np.nan))
                continue
            first = (promise.start - held_start) // STEP
            before = usual[first : first + seconds // STEP].mean()
            lowest = engine.lowest_level(promise.start, seconds)
            rows.append(
                (
                    lowest <= promise.watts,
                    lowest <= promise.forecast_watts,
                    before - promise.watts,
                    before - lowest,
                    (before - promise.watts) / before,
                )
            )
        kept, bare, cut, perfect, share = np.array(rows, dtype=float).T
        made = int(np.isfinite(kept).sum())
        print(
            f"| {minutes} min | {made} | {np.nansum(kept):.0f} ({np.nanmean(kept):.1%}) "
            f"| {np.nanmean(bare):.0%} | {cut.mean() / 1e3:.0f} kW ({np.nanmean(share):.0%}) "
            f"| {cut.sum() / perfect.sum():.0%} |"
        )

    print("\nSize against safety, over the same promises of 30 and 60 minutes:\n")
    print("| Asked for | Kept | Average cut | Share of perfect |")
    print("| ---: " * 4 + "|")
    for confidence in CONFIDENCES:
        kept, cuts, best = [], [], []
        for seconds in (1800, 3600):
            for now in range(engine.first_forecast(), held_end - HOUR - seconds + 1, HOUR):
                if len(engine.scores(now, seconds)) < windows_needed(max(CONFIDENCES)):
                    continue
                promise = engine.promise(now, seconds, confidence)
                first = (now + HOUR - held_start) // STEP
                before = usual[first : first + seconds // STEP].mean()
                lowest = engine.lowest_level(now + HOUR, seconds)
                kept.append(promise is not None and lowest <= promise.watts)
                cuts.append(0.0 if promise is None else before - promise.watts)
                best.append(before - lowest)
        print(
            f"| {confidence:.0%} | {np.mean(kept):.0%} | {np.mean(cuts) / 1e3:.0f} kW "
            f"| {np.sum(cuts) / np.sum(best):.0%} |"
        )


if __name__ == "__main__":
    main()
