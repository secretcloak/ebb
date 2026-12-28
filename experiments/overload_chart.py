"""Draws what a line carries after another one has failed, with and without Ebb.

    python experiments/overload_chart.py data/networks/illinois-200.json \\
        data/replays/azure-2024.ebbr docs/overload.svg

Needs matplotlib.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib
import numpy as np
from ebb.hosting import Planner
from ebb.network import read
from ebb.overload import fail
from overload_events import CUT, DELAY, power_shares

matplotlib.use("svg")
import matplotlib.pyplot as plt

INK, QUIET, GRID, SURFACE = "#191919", "#666666", "#e4e4e4", "#ffffff"
WITH, WITHOUT = "#2a78d6", "#e34948"
PLACE, TRAFFIC = "Peoria 3", 1  # The traffic of the busiest of the three hours.
BEFORE, AFTER = 30, 180  # Seconds.


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("network", type=Path)
    parser.add_argument("replay", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    region = read(args.network)
    station = [s.name for s in region.stations].index(PLACE)
    peak = int(region.area_load.sum(axis=1).argmax())
    planner = Planner(region, peak, region.entrance(station))
    schedule = planner.plan(CUT)
    assert schedule is not None
    worst = max(
        (fail(planner, schedule, branch, np.ones(AFTER)) for branch in planner.failures),
        key=lambda overload: overload.highest.max(),
    )
    shares = power_shares(args.replay)[TRAFFIC][: AFTER - DELAY]
    answered = fail(planner, schedule, worst.branch, shares, DELAY)
    planner.draw(schedule.megawatts)
    normal = planner.network.flow([*schedule.generation, 0.0])
    before = 100 * normal.mva[worst.line] / planner.limit[worst.line]
    print(
        f"{PLACE}, {schedule.megawatts:.0f} MW: {region.branch_name(worst.branch)} fails, and "
        f"{region.branch_name(worst.line)} goes from {before:.0f}% to "
        f"{100 * worst.loading[0]:.0f}%. "
        f"With Ebb it is above its limit for {answered.seconds_above():.0f} s."
    )

    plt.rcParams.update(
        {
            "font.family": "sans-serif",
            "font.size": 11,
            "svg.fonttype": "path",
            "svg.hashsalt": "ebb",
        }
    )
    figure, axes = plt.subplots(figsize=(8.5, 4.4), facecolor=SURFACE)
    axes.axhline(100, color=QUIET, linewidth=1.5, linestyle=(0, (4, 3)))
    axes.text(AFTER, 101, "Limit of the line", color=QUIET, ha="right", va="bottom")
    for overload, color, name, above in (
        (worst, WITHOUT, "Without Ebb", 2.0),
        (answered, WITH, f"With Ebb, which gives up {CUT:.0%} of the power", -2.0),
    ):
        seconds = np.concatenate([[-BEFORE, 0], overload.seconds])
        axes.plot(
            seconds, np.concatenate([[before, before], 100 * overload.loading]), color=color, lw=2
        )
        axes.text(
            AFTER,
            100 * overload.loading[-1] + above,
            name,
            color=INK,
            ha="right",
            va="bottom" if above > 0 else "top",
        )
    axes.annotate(
        "Another line fails",
        (0, before),
        (-6, 40),
        textcoords="offset points",
        color=QUIET,
        ha="right",
        va="center",
    )
    axes.set_xlim(-BEFORE, AFTER)
    axes.set_xticks(range(-BEFORE, AFTER + 1, 30))
    axes.set_ylim(60, 135)
    axes.set_xlabel("Seconds since the failure", color=QUIET)
    axes.set_ylabel("Load of the line, % of its limit", color=QUIET)
    axes.grid(axis="y", color=GRID, linewidth=0.8)
    axes.set_axisbelow(True)
    axes.tick_params(colors=QUIET, length=0)
    for side in axes.spines.values():
        side.set_visible(False)
    figure.tight_layout()
    figure.savefig(args.output, metadata={"Date": None})


if __name__ == "__main__":
    main()
