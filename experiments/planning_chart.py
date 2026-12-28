"""Draws the same simulated grid event with the simple controller and with the one that plans ahead.

    python experiments/planning_chart.py data/replays/azure-2024.ebbr docs/planning.svg

Needs matplotlib.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib
import numpy as np
from ebb._engine import BatteryConfig, BuildingConfig, Replay, TrainingJobConfig
from ebb.events import EventResult, run_event

matplotlib.use("svg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle

INK, QUIET, GRID, SURFACE = "#191919", "#666666", "#e4e4e4", "#ffffff"
REQUESTS, TRAINING, BUILDING, BATTERY = "#2a78d6", "#1baf7a", "#eda100", "#e87ba4"
LIMIT = "#191919"
HOUR, CUT, MINUTES, AFTER = 53.0, 0.3, 60, 10
AVERAGE = 15  # Seconds.
EVERY = 10  # Seconds between two points.


def smooth(watts: np.ndarray) -> np.ndarray:
    return np.convolve(watts, np.ones(AVERAGE) / AVERAGE, mode="valid")[::EVERY] / 1e3


def draw(axes: plt.Axes, r: EventResult, title: str, named: bool) -> None:
    machines, training = r.machines, r.training
    helped = -np.minimum(r.battery, 0)
    building = r.power - machines - r.battery
    parts = [machines - training, training, building + np.maximum(r.battery, 0) - helped, helped]
    minutes = np.arange(0, len(machines) - AVERAGE + 1, EVERY) / 60
    colors = [REQUESTS, TRAINING, BUILDING, BATTERY]
    axes.stackplot(
        minutes, [smooth(p) for p in parts], colors=colors, edgecolor=SURFACE, linewidth=0.8
    )
    axes.hlines(r.target / 1e3, 0, MINUTES, color=LIMIT, linewidth=1.8, linestyle=(0, (4, 2)))
    lost = 512 * sum(r.training_delay) / 3600 + r.waiting_gpu_seconds / 3600
    axes.set_title(title, loc="left", color=INK, fontsize=12, fontweight="bold", pad=22)
    axes.text(
        0, 1.03, f"{lost:.0f} GPU-hours of work postponed", transform=axes.transAxes, color=QUIET
    )
    if named:
        middle = len(minutes) // 2
        base = 0.0
        for name, part in zip(("Requests", "Training", "Cooling and losses"), parts, strict=False):
            height = float(smooth(part)[middle])
            axes.text(
                30,
                base + height / 2,
                name,
                color=SURFACE if base < 1 else INK,
                ha="center",
                va="center",
            )
            base += height
    axes.set_xlim(0, MINUTES + AFTER)
    axes.set_facecolor(SURFACE)
    axes.set_xlabel("Minutes since the grid asked", color=QUIET)
    axes.grid(axis="y", color=GRID, linewidth=0.8)
    axes.set_axisbelow(True)
    axes.tick_params(colors=QUIET, length=0)
    for side in axes.spines.values():
        side.set_visible(False)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    replay = Replay.parse(args.replay.read_bytes())
    plt.rcParams.update(
        {
            "font.family": "sans-serif",
            "font.size": 11,
            "svg.fonttype": "path",
            "svg.hashsalt": "ebb",
        }
    )
    figure, both = plt.subplots(1, 2, figsize=(11, 4.8), sharey=True, facecolor=SURFACE)
    for axes, plan in zip(both, (False, True), strict=True):
        job = TrainingJobConfig()
        result = run_event(
            replay,
            replay.common_start + round(HOUR * 3600),
            CUT,
            MINUTES,
            AFTER,
            training=[job, job],
            building=BuildingConfig(),
            battery=BatteryConfig(2.5e5, 2.5e5 * 900),
            plan_ahead=plan,
        )
        draw(axes, result, "Plans ahead" if plan else "The simple controller", True)
        if not plan:
            axes.text(2, result.target / 1e3 + 25, "Limit from the grid", color=INK, va="bottom")
    both[0].set_ylabel("Power of a simulated site, kW", color=QUIET)
    handles = [Rectangle((0, 0), 1, 1, color=c) for c in (REQUESTS, TRAINING, BUILDING, BATTERY)]
    figure.legend(
        handles,
        ["Requests", "Training", "Cooling and losses", "Covered by the battery"],
        loc="lower center",
        ncols=4,
        frameon=False,
    )
    figure.tight_layout(rect=(0, 0.06, 1, 1))
    figure.savefig(args.output, metadata={"Date": None})


if __name__ == "__main__":
    main()
