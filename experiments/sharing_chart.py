"""Draws what a site uses its power for during a grid event, alone and with another one.

    python experiments/sharing_chart.py data/replays/azure-2024.ebbr docs/sharing.svg

Needs matplotlib.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib
import numpy as np
import numpy.typing as npt
from ebb._engine import Replay
from sharing_events import highest_usual, run

matplotlib.use("svg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle

INK, QUIET, GRID, SURFACE = "#191919", "#666666", "#e4e4e4", "#ffffff"
REQUESTS, TRAINING, BUILDING, BATTERY = "#2a78d6", "#1baf7a", "#eda100", "#e87ba4"
HOUR, CUT, MINUTES = 26.0, 0.2, 60
AVERAGE = 15  # Seconds.
EVERY = 10  # Seconds between two points.


def smooth(watts: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    return np.convolve(watts, np.ones(AVERAGE) / AVERAGE, mode="valid")[::EVERY] / 1e3


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--usual", type=Path, default=Path("data/twin/usual-power.csv"))
    args = parser.parse_args()
    replay = Replay.parse(args.replay.read_bytes())
    most = highest_usual(args.usual)
    plt.rcParams.update(
        {
            "font.family": "sans-serif",
            "font.size": 11,
            "svg.fonttype": "path",
            "svg.hashsalt": "ebb",
        }
    )
    colors = [REQUESTS, TRAINING, BUILDING, BATTERY]
    figure, both = plt.subplots(1, 2, figsize=(11, 4.8), sharey=True, facecolor=SURFACE)
    for axes, share in zip(both, (False, True), strict=True):
        result = run(replay, most, CUT, HOUR, share)
        site = result.sites[0]
        assert site.target is not None
        helped = -np.minimum(site.battery, 0)
        building = site.power - site.serving - site.training - np.minimum(site.battery, 0) - helped
        parts = [site.serving, site.training, building, helped]
        minutes = np.arange(0, MINUTES * 60 - AVERAGE + 1, EVERY) / 60
        axes.stackplot(
            minutes, [smooth(p) for p in parts], colors=colors, edgecolor=SURFACE, linewidth=0.8
        )
        axes.hlines(site.target / 1e3, 0, MINUTES, color=INK, linewidth=1.8, linestyle=(0, (4, 2)))
        title = "With another data center" if share else "Alone"
        axes.set_title(title, loc="left", color=INK, fontsize=12, fontweight="bold", pad=22)
        axes.text(
            0,
            1.03,
            f"{result.postponed_gpu_hours:.0f} GPU-hours of work postponed",
            transform=axes.transAxes,
            color=QUIET,
        )
        base = 0.0
        for name, part in zip(("Requests", "Training", "Cooling and losses"), parts, strict=False):
            height = float(smooth(part).mean())
            axes.text(
                MINUTES / 2,
                base + height / 2,
                name,
                color=SURFACE if base < 1 else INK,
                ha="center",
                va="center",
            )
            base += height
        axes.set_xlim(0, MINUTES)
        axes.set_facecolor(SURFACE)
        axes.set_xlabel("Minutes since the grid asked", color=QUIET)
        axes.grid(axis="y", color=GRID, linewidth=0.8)
        axes.set_axisbelow(True)
        axes.tick_params(colors=QUIET, length=0)
        for side in axes.spines.values():
            side.set_visible(False)
        axes.text(2, site.target / 1e3 + 25, "Limit from the grid", color=INK, va="bottom")
    both[0].set_ylabel("Power of the site that was asked, kW", color=QUIET)
    figure.legend(
        [Rectangle((0, 0), 1, 1, color=c) for c in colors],
        ["Requests", "Training", "Cooling and losses", "Covered by the battery"],
        loc="lower center",
        ncols=4,
        frameon=False,
    )
    figure.tight_layout(rect=(0, 0.06, 1, 1))
    figure.savefig(args.output, metadata={"Date": None})


if __name__ == "__main__":
    main()
