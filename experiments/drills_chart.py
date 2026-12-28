"""Draws the power of the site in every failure drill, and prints the table of docs/drills.md.

    python experiments/drills_chart.py data/results/drills docs/drills.svg

Needs matplotlib.
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import matplotlib
import numpy as np
from drills import CUT, DRILLS, FAULT

matplotlib.use("svg")
import matplotlib.pyplot as plt

INK, QUIET, GRID, SURFACE = "#191919", "#666666", "#e4e4e4", "#ffffff"
OURS, LIMIT = "#257de0", "#d03b3b"
AVERAGE = 15  # Seconds.


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    plt.rcParams.update(
        {
            "font.family": "sans-serif",
            "font.size": 10,
            "svg.fonttype": "path",
            "svg.hashsalt": "ebb",
        }
    )
    figure, grid = plt.subplots(3, 3, figsize=(10, 7), sharex=True, sharey=True, facecolor=SURFACE)
    print("| What breaks | Average | Highest half minute after | Failed requests |")
    print("| --- | ---: | ---: | ---: |")
    for axes, name in zip(grid.flat, DRILLS, strict=True):
        summary = json.loads((args.results / f"{name}.json").read_text())
        average = summary["average_kw"] / summary["limit_kw"]
        highest = summary["highest_half_minute_after_the_fault_kw"] / summary["limit_kw"]
        print(
            f"| {summary['what']} | {average:.1%} | {highest:.1%} "
            f"| {summary['failed']} of {summary['requests']:,} |"
        )
        with (args.results / f"{name}.csv").open() as file:
            rows = list(csv.DictReader(file))
        during = [i for i, row in enumerate(rows) if row["limit_watts"]]
        begin, end = during[0], during[-1]
        minutes = (np.arange(len(rows)) - begin) / 60
        usual = summary["limit_kw"] / (1 - CUT) * 1e3
        power = np.array([float(row["watts"]) for row in rows]) / usual * 100
        smooth = np.convolve(power, np.ones(AVERAGE) / AVERAGE, mode="valid")
        axes.set_facecolor(SURFACE)
        axes.plot(minutes[AVERAGE - 1 :], smooth, color=OURS, linewidth=1.6)
        axes.hlines(
            (1 - CUT) * 100, minutes[begin], minutes[end], color=LIMIT, linewidth=1.4,
            linestyle=(0, (4, 2)),
        )  # fmt: skip
        if name != "nothing":
            axes.axvline(FAULT / 60, color=QUIET, linewidth=0.9, linestyle=(0, (1, 2)))
        axes.set_title(summary["what"], color=INK, fontsize=10, loc="left")
        axes.set_xlim(-1.5, 7)
        axes.set_ylim(0, 115)
        axes.grid(axis="y", color=GRID, linewidth=0.8)
        axes.set_axisbelow(True)
        axes.tick_params(colors=QUIET, length=0)
        for side in axes.spines.values():
            side.set_visible(False)
    first = grid.flat[0]
    first.text(3, 84, "Limit from the grid", color=INK, ha="center", fontsize=9)
    first.text(3, 70, "Measured power", color=INK, ha="center", va="top", fontsize=9)
    grid.flat[1].text(FAULT / 60 + 0.15, 6, "Here it breaks", color=INK, fontsize=9)
    figure.supxlabel("Minutes since the grid asked", color=QUIET, fontsize=10)
    figure.supylabel("Power, % of a normal day", color=QUIET, fontsize=10)
    figure.tight_layout()
    figure.savefig(args.output, metadata={"Date": None})


if __name__ == "__main__":
    main()
