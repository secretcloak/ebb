"""Draws how often a site keeps the promises that earn it the most, for different penalties.

    python experiments/penalties_chart.py data/results/penalties.csv docs/penalties.svg

Needs matplotlib.
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

import matplotlib
import numpy as np

matplotlib.use("svg")
import matplotlib.pyplot as plt

INK, QUIET, GRID, SURFACE = "#191919", "#666666", "#e4e4e4", "#ffffff"
MEASURED, THEORY = "#2a78d6", "#9a9a9a"
MOST = 50


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("penalties", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with args.penalties.open() as file:
        rows = list(csv.DictReader(file))
    penalties = sorted({float(row["penalty"]) for row in rows} - {0.0})
    kept = [
        100 * float(np.mean([int(r["kept"]) for r in rows if float(r["penalty"]) == p]))
        for p in penalties
    ]
    plt.rcParams.update(
        {
            "font.family": "sans-serif",
            "font.size": 11,
            "svg.fonttype": "path",
            "svg.hashsalt": "ebb",
        }
    )
    figure, axes = plt.subplots(figsize=(8, 4.4), facecolor=SURFACE)
    smooth = np.geomspace(0.5, MOST, 400)
    axes.plot(
        smooth,
        100 * np.maximum(0, 1 - 1 / smooth),
        color=THEORY,
        linewidth=2,
        linestyle=(0, (4, 2)),
        label="In theory",
    )
    axes.plot(
        penalties, kept, color=MEASURED, linewidth=2, marker="o", markersize=8, label="Simulated"
    )
    for penalty, share in zip(penalties, kept, strict=True):
        if penalty in (1, 2, 5, 20):
            axes.text(penalty * 1.07, share - 5, f"{share:.0f}%", color=INK, va="center")
    axes.set_xscale("log")
    ticks = [0.5, 1, 2, 5, 10, 20, 50]
    axes.set_xticks(ticks, [f"{t:g}" for t in ticks])
    axes.set_xticks([], minor=True)
    axes.set_ylim(-3, 105)
    axes.set_yticks(range(0, 101, 20), [f"{y}%" for y in range(0, 101, 20)])
    axes.set_xlabel("Penalty for a missing kilowatt, in units of the pay for one", color=QUIET)
    axes.set_ylabel("Promises that are kept", color=QUIET)
    axes.set_facecolor(SURFACE)
    axes.grid(axis="y", color=GRID, linewidth=0.8)
    axes.set_axisbelow(True)
    axes.tick_params(colors=QUIET, length=0)
    for side in axes.spines.values():
        side.set_visible(False)
    axes.legend(loc="upper left", frameon=False)
    figure.tight_layout()
    figure.savefig(args.output, metadata={"Date": None})


if __name__ == "__main__":
    main()
