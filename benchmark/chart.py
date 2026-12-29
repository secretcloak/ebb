"""Draws how the score depends on the site and the cut, from the files in benchmark/results.

    python benchmark/chart.py

Needs matplotlib.
"""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib
from table import DOCS, HERE, by_kind

matplotlib.use("svg")
import matplotlib.pyplot as plt

INK, QUIET, GRID, SURFACE = "#191919", "#666666", "#e4e4e4", "#ffffff"
SERIES = (
    ("agreed", "Ebb, with agreed slowdowns", "#257de0", "o"),
    ("powerslider", "PowerSlider style", "#f47230", "s"),
    ("planner", "Ebb, planner", "#00b894", "D"),
    ("tiers", "Emerald AI style", "#f2a600", "^"),
    ("uniform", "Same cap for everyone", "#ee7fac", "v"),
)
SITES = (
    ("answers", "Only answers requests"),
    ("trains", "Also trains models"),
    ("battery", "Trains, and has a battery"),
)


def main() -> None:
    plt.rcParams.update(
        {
            "font.family": "sans-serif",
            "font.size": 11,
            "svg.fonttype": "path",
            "svg.hashsalt": "ebb",
        }
    )
    scores = {
        key: by_kind(json.loads(Path(HERE / "results/cuts" / f"{key}.json").read_text()))
        for key, *_ in SERIES
    }
    figure, panels = plt.subplots(1, 3, figsize=(10, 4.6), sharey=True, facecolor=SURFACE)
    for axes, (site, title) in zip(panels, SITES, strict=True):
        cuts = [kind.split(", ")[1] for kind in scores["planner"] if kind.startswith(site)]
        for key, label, color, marker in reversed(SERIES):
            line = [scores[key][f"{site}, {cut}"] for cut in cuts]
            axes.plot(
                cuts,
                line,
                color=color,
                linewidth=2,
                marker=marker,
                markersize=8,
                markeredgecolor=SURFACE,
                markeredgewidth=1.5,
                label=label,
                clip_on=False,
                zorder=3,
            )
        axes.set_title(title, color=INK, fontsize=11, loc="left", pad=12)
        axes.set_ylim(0, 100)
        axes.set_xlim(-0.25, len(cuts) - 0.75)
        axes.set_xlabel("Size of the cut", color=QUIET)
        axes.set_facecolor(SURFACE)
        axes.grid(axis="y", color=GRID, linewidth=0.8)
        axes.set_axisbelow(True)
        axes.tick_params(colors=QUIET, length=0)
        for side in axes.spines.values():
            side.set_visible(False)
    panels[0].set_ylabel("Score", color=QUIET)
    handles, labels = panels[0].get_legend_handles_labels()
    figure.legend(
        handles[::-1], labels[::-1], loc="lower center", ncols=3, frameon=False, labelcolor=INK
    )
    figure.tight_layout(rect=(0, 0.13, 1, 1), w_pad=2.5)
    figure.savefig(DOCS / "rivals.svg", metadata={"Date": None})


if __name__ == "__main__":
    main()
