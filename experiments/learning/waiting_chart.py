"""Draws how much power is saved if some of the flexible requests wait.

    python experiments/learning/waiting_chart.py data/replays/azure-2024.ebbr docs/waiting.svg

Needs matplotlib and PyTorch.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib
import numpy as np
from ebb._engine import Demand, FleetConfig, Replay
from world import FIRST, planner_of, read_demand

matplotlib.use("svg")
import matplotlib.pyplot as plt

INK, QUIET, GRID, SURFACE, BLUE = "#191919", "#666666", "#e4e4e4", "#ffffff", "#2a78d6"
EVERY = 30  # Minutes of the recording between two samples.
SHARES = np.linspace(0, 1, 21)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    fleet = FleetConfig()
    planner = planner_of(fleet)
    demand = read_demand(Replay.parse(args.replay.read_bytes()), fleet)[::EVERY]
    saved = np.zeros((len(demand), len(SHARES)))
    for i, minute in enumerate(demand):
        work = [Demand(*map(float, row)) for row in minute]
        watts = [planner.at_effort(work, share, fleet.servers).watts for share in SHARES]
        saved[i] = (watts[0] - np.array(watts)) / 1e3
    mean = saved.mean(axis=0)
    first = float(np.interp(FIRST, SHARES, mean))
    print(f"the first tenth saves {first:.0f} kW, everything {mean[-1]:.0f} kW")

    plt.rcParams.update(
        {
            "font.size": 11,
            "svg.fonttype": "path",
            "svg.hashsalt": "ebb",
            "font.family": "sans-serif",
        }
    )
    figure, axes = plt.subplots(figsize=(7.5, 4.2), facecolor=SURFACE)
    axes.plot([0, 100], [0, mean[-1]], color=QUIET, linewidth=1.5, linestyle=(0, (4, 3)))
    axes.plot(100 * SHARES, mean, color=BLUE, linewidth=2)
    axes.plot(100 * FIRST, first, "o", color=BLUE, markersize=9, markeredgecolor=SURFACE)
    axes.annotate(
        f"One in ten: {first:.0f} kW",
        (100 * FIRST, first),
        (11, -4),
        textcoords="offset points",
        color=INK,
        ha="left",
        va="center",
    )
    axes.annotate(
        "What the planner assumed before",
        (50, 0.5 * mean[-1]),
        (10, -12),
        textcoords="offset points",
        color=QUIET,
        va="top",
    )
    axes.set_xlim(0, 100)
    axes.set_ylim(0, 1.12 * mean[-1])
    axes.set_xlabel("Share of the flexible requests that wait, %", color=QUIET)
    axes.set_ylabel("Power saved, kW", color=QUIET)
    axes.grid(axis="y", color=GRID, linewidth=0.8)
    axes.set_axisbelow(True)
    axes.tick_params(colors=QUIET, length=0)
    for side in axes.spines.values():
        side.set_visible(False)
    figure.tight_layout()
    figure.savefig(args.output, metadata={"Date": None})


if __name__ == "__main__":
    main()
