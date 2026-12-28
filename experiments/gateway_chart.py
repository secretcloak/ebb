"""Draws the power of the live gateway through a grid event, next to the same traffic without one.

    python experiments/gateway_chart.py data/results/gateway-event-power.csv docs/gateway-event.svg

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
OURS, OTHER, LIMIT = "#257de0", "#9c9c9c", "#d03b3b"
AVERAGE = 15  # Seconds.


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("power", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with args.power.open() as file:
        rows = list(csv.DictReader(file))
    event = [i for i, row in enumerate(rows) if row["phase"] == "event"]
    begin, end = event[0], event[-1]
    minutes = (np.arange(len(rows)) - begin) / 60

    def smooth(name: str) -> np.ndarray:
        watts = np.array([float(row[name]) for row in rows]) / 1e3
        return np.convolve(watts, np.ones(AVERAGE) / AVERAGE, mode="valid")

    plt.rcParams.update(
        {
            "font.family": "sans-serif",
            "font.size": 11,
            "svg.fonttype": "path",
            "svg.hashsalt": "ebb",
        }
    )
    figure, axes = plt.subplots(figsize=(10, 4.4), facecolor=SURFACE)
    axes.set_facecolor(SURFACE)
    shown = minutes[AVERAGE - 1 :]
    axes.plot(shown, smooth("watts_without_ebb"), color=OTHER, linewidth=1.3)
    axes.plot(shown, smooth("watts"), color=OURS, linewidth=1.8)
    limit = float(rows[begin]["target_watts"]) / 1e3
    axes.hlines(
        limit, minutes[begin], minutes[end], color=LIMIT, linewidth=1.8, linestyle=(0, (4, 2))
    )
    middle = (minutes[begin] + minutes[end]) / 2
    axes.text(middle, limit + 1.2, "Limit from the grid", color=INK, ha="center", va="bottom")
    axes.text(middle, limit - 2.2, "With Ebb", color=INK, ha="center", va="top")
    axes.text(middle, 37.5, "The same traffic without Ebb", color=INK, ha="center", va="bottom")
    axes.set_ylim(0, 42)
    axes.set_xlim(-4, minutes[end] + 25)
    axes.set_xlabel("Minutes since the grid asked", color=QUIET)
    axes.set_ylabel("Power of 16 simulated servers, kW", color=QUIET)
    axes.grid(axis="y", color=GRID, linewidth=0.8)
    axes.set_axisbelow(True)
    axes.tick_params(colors=QUIET, length=0)
    for side in axes.spines.values():
        side.set_visible(False)
    figure.tight_layout()
    figure.savefig(args.output, metadata={"Date": None})


if __name__ == "__main__":
    main()
