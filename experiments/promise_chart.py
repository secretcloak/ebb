"""Draws the chart of promises made against promises kept.

    python experiments/promise_chart.py data/twin/usual-power.csv data/results docs/promises.svg

It shows the 30-minute events, one for every hour. Needs matplotlib.
"""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
from pathlib import Path

import matplotlib
import numpy as np

matplotlib.use("svg")
import matplotlib.dates as dates
import matplotlib.pyplot as plt

INK, QUIET, GRID, SURFACE = "#191919", "#666666", "#e4e4e4", "#ffffff"
PROMISED, MISSED = "#257de0", "#d03b3b"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("usual", type=Path)
    parser.add_argument("results", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with (args.results / "grid-events.csv").open() as file:
        events = [r for r in csv.DictReader(file) if r["minutes"] == "30"]
    when = [datetime.fromtimestamp(int(r["start"]), timezone.utc) for r in events]
    promised = np.array([float(r["promised"]) for r in events]) / 1e3
    measured = np.array([float(r["highest_interval"]) for r in events]) / 1e3
    kept = np.array([r["kept"] == "1" for r in events])
    usual = np.loadtxt(args.usual, delimiter=",", skiprows=1)
    usual = usual[
        (usual[:, 0] >= int(events[0]["start"])) & (usual[:, 0] < int(events[-1]["start"]) + 3600)
    ]

    plt.rcParams.update(
        {
            "font.family": "sans-serif",
            "font.size": 11,
            "svg.fonttype": "path",
            "svg.hashsalt": "ebb",
        }
    )
    figure, axes = plt.subplots(figsize=(10, 4.8), facecolor=SURFACE)
    axes.set_facecolor(SURFACE)
    axes.plot(
        [datetime.fromtimestamp(t, timezone.utc) for t in usual[:, 0]],
        usual[:, 1] / 1e3,
        color="#9c9c9c",
        linewidth=1.5,
    )
    hour = dates.num2timedelta(1 / 24)
    axes.hlines(promised, when, [t + hour for t in when], color=PROMISED, linewidth=2)
    middle = np.array([t + hour / 2 for t in when])
    axes.scatter(
        middle[kept], measured[kept], s=26, color=INK, edgecolor=SURFACE, linewidth=0.8, zorder=3
    )
    axes.scatter(
        middle[~kept],
        measured[~kept],
        s=60,
        color=MISSED,
        marker="X",
        edgecolor=SURFACE,
        linewidth=0.8,
        zorder=4,
    )
    axes.set_ylim(0, 720)
    axes.set_xlim(when[0] - 3 * hour, when[-1] + 7 * hour)
    axes.set_ylabel("Power, kW", color=QUIET)
    axes.xaxis.set_major_locator(dates.DayLocator())
    axes.xaxis.set_major_formatter(dates.DateFormatter("%a %d May", tz=timezone.utc))
    axes.tick_params(colors=QUIET, length=0)
    axes.grid(axis="y", color=GRID, linewidth=0.8)
    axes.set_axisbelow(True)
    for side in ("top", "right", "left"):
        axes.spines[side].set_visible(False)
    axes.spines["bottom"].set_color(GRID)
    handles = [
        plt.Line2D([], [], color="#9c9c9c", linewidth=1.5, label="Usual power"),
        plt.Line2D([], [], color=PROMISED, linewidth=2, label="Promised level, an hour ahead"),
        plt.Line2D(
            [],
            [],
            color=INK,
            marker="o",
            linestyle="",
            markersize=5,
            label="Measured, highest 5 min",
        ),
        plt.Line2D(
            [], [], color=MISSED, marker="X", linestyle="", markersize=8, label="Promise broken"
        ),
    ]
    axes.legend(
        handles=handles, loc="lower left", ncols=4, frameon=False, labelcolor=INK, fontsize=10
    )
    figure.suptitle(
        f"{kept.sum()} of {len(kept)} promises kept",
        x=0.012,
        ha="left",
        color=INK,
        fontsize=15,
        fontweight="bold",
    )
    axes.set_title(
        "Simulated 30-minute grid events, one an hour, on recorded traffic (times in UTC)",
        loc="left",
        color=QUIET,
        fontsize=10.5,
        x=-0.062,
    )
    figure.tight_layout()
    figure.savefig(args.output, metadata={"Date": None})


if __name__ == "__main__":
    main()
