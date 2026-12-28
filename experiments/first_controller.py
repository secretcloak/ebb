"""Measures the first controller on grid events spread over five days of real traffic.

python experiments/first_controller.py data/replays/azure-2024.ebbr
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ebb._engine import Replay
from ebb.events import EventResult, run_event

# Hours into the recording: two in each day, at different times of day.
HOURS = (4.0, 14.5, 26.0, 38.5, 53.0, 62.5, 79.0, 88.0, 99.5, 110.0)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("--cuts", type=float, nargs="+", default=[0.15, 0.2, 0.25, 0.3])
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()
    replay = Replay.parse(args.replay.read_bytes())

    def run(case: tuple[float, float]) -> EventResult:
        hour, cut = case
        return run_event(replay, replay.common_start + round(hour * 3600), cut)

    cases = [(hour, cut) for cut in args.cuts for hour in HOURS]
    with ThreadPoolExecutor(args.threads) as pool:
        results = dict(zip(cases, pool.map(run, cases), strict=True))

    print(
        "| Cut | Hour | Before, kW | Target | Reached after | Highest 5 min | Out of reach |",
        end="",
    )
    print(" Urgent | Standard | Peak before | Peak after | Caught up after | Kept |")
    print("| ---: " * 12 + "| --- |")
    for (hour, cut), r in results.items():
        reached = "never" if r.reached_after is None else f"{r.reached_after} s"
        caught = "over 60 min" if r.recovered_after is None else f"{r.recovered_after / 60:.0f} min"
        print(
            f"| {cut:.0%} | {hour:g} | {r.baseline / 1e3:.0f} | {r.target / 1e3:.0f} | {reached} "
            f"| {r.highest_interval / 1e3:.0f} | {r.shortfall / 1e3:.0f} "
            f"| {r.urgent_total:.2f}x | {r.standard_total:.2f}x "
            f"| {r.highest_minute_after / 1e3:.0f} | {r.highest_minute_after_twin / 1e3:.0f} "
            f"| {caught} | {'yes' if r.kept else 'no'} |"
        )
    print()
    for cut in args.cuts:
        group = [r for (_, c), r in results.items() if c == cut]
        kept = sum(r.kept for r in group)
        worst = max(r.urgent_total for r in group)
        print(f"{cut:.0%}: kept {kept} of {len(group)}, worst urgent slowdown {worst:.2f}x")


if __name__ == "__main__":
    main()
