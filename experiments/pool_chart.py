"""Draws what four data centers can promise together and separately.

    python experiments/pool_chart.py data/results/pool-promises.csv docs/pooling.svg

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
SERIES = (
    ("together_cut", "One promise together", "#2a78d6"),
    ("separate_cut", "Four separate promises", "#eda100"),
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("promises", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with args.promises.open() as file:
        rows = list(csv.DictReader(file))
    failing = sorted({float(row["failing"]) for row in rows})
    plt.rcParams.update(
        {
            "font.family": "sans-serif",
            "font.size": 11,
            "svg.fonttype": "path",
            "svg.hashsalt": "ebb",
        }
    )
    figure, axes = plt.subplots(figsize=(8, 4.4), facecolor=SURFACE)
    for name, label, color in SERIES:
        cuts = [
            float(np.mean([float(r[name]) for r in rows if float(r["failing"]) == f])) / 1e3
            for f in failing
        ]
        percent = [100 * f for f in failing]
        axes.plot(percent, cuts, color=color, linewidth=2, marker="o", markersize=8, label=label)
        axes.text(percent[-1] + 0.12, cuts[-1], f"{cuts[-1]:.0f}", color=INK, va="center")
        above = 28 if name == "together_cut" else -28
        axes.text(0, cuts[0] + above, f"{cuts[0]:.0f}", color=INK, va="center", ha="center")
    axes.set_xlim(-0.25, 5.5)
    axes.set_ylim(0, 850)
    axes.set_xticks(range(6), [f"{x}%" for x in range(6)])
    axes.set_xlabel("Probability that a site does not answer in an event", color=QUIET)
    axes.set_ylabel("Promised cut of all four sites, kW", color=QUIET)
    axes.set_facecolor(SURFACE)
    axes.grid(axis="y", color=GRID, linewidth=0.8)
    axes.set_axisbelow(True)
    axes.tick_params(colors=QUIET, length=0)
    for side in axes.spines.values():
        side.set_visible(False)
    axes.legend(loc="lower left", frameon=False)
    figure.tight_layout()
    figure.savefig(args.output, metadata={"Date": None})


if __name__ == "__main__":
    main()
