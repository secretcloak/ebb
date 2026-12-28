"""Scores the simulated grid events by PJM's rules and by the market monitor's.

    python experiments/settlement.py data/twin/usual-power.csv data/results

In a simulation we also know the truth, because a twin of the data center served the same requests
without the event. So this says how far each method is from what really happened.
"""

from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
from ebb.settlement import (
    HOUR,
    Metered,
    customer_baseline,
    monitor_score,
    peak_load_contribution,
    pjm_score,
)

EASTERN = ZoneInfo("America/New_York")
PEAK_HOUR = 17  # PJM's summer peaks mostly fall in the hour that begins at 5 pm Eastern.
STEPS_PER_HOUR = 12


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("usual", type=Path)
    parser.add_argument("results", type=Path)
    args = parser.parse_args()

    record = np.loadtxt(args.usual, delimiter=",", skiprows=1)
    usual = Metered(int(record[0, 0]), 300, record[:, 1])
    with (args.results / "grid-events.csv").open() as file:
        events = [{k: float(v or "nan") for k, v in r.items()} for r in csv.DictReader(file)]
    power: dict[tuple[int, int], list[tuple[float, float]]] = defaultdict(list)
    with (args.results / "grid-events-power.csv").open() as file:
        for r in csv.DictReader(file):
            key = int(r["minutes"]), int(r["start"])
            power[key].append((float(r["watts"]), float(r["watts_without_event"])))

    peaks = []
    for day in range(13, 17):  # The four weekdays in the recording.
        peak = int(datetime(2024, 5, day, PEAK_HOUR, tzinfo=EASTERN).timestamp())
        if usual.between(peak, peak + HOUR) is not None:
            peaks.append(peak)
    peak_load = peak_load_contribution(usual, peaks)
    print(f"Peak load contribution: {peak_load / 1e3:.0f} kW, from {len(peaks)} weekdays\n")

    rows = []
    for event in events:
        start, minutes, level = int(event["start"]), int(event["minutes"]), event["promised"]
        if minutes < 60:
            continue  # PJM meters by the hour, and does not score events of under 30 minutes.
        # The record has at most three earlier weekdays, where the rule wants five.
        found = None
        for days in (3, 2):
            found = found or customer_baseline(usual, start, minutes // 60, EASTERN, days)
        if found is None or datetime.fromtimestamp(start, EASTERN).weekday() >= 5:
            continue
        load, twin = np.array(power[minutes, start]).T
        baseline = np.repeat(found[0], STEPS_PER_HOUR)
        rows.append(
            {
                "start": start,
                "minutes": minutes,
                "kept": int(event["kept"]),
                "baseline_days": found[1],
                "committed": round(float((twin - level).mean())),
                "truth": round(float((twin - load).mean())),
                "pjm": round(
                    pjm_score(load.reshape(-1, STEPS_PER_HOUR).mean(axis=1), level, peak_load).watts
                ),
                "monitor": round(monitor_score(load, level, baseline).watts),
                "pjm_share": round(pjm_score(load, level, peak_load).share, 3),
                "monitor_share": round(monitor_score(load, level, baseline).share, 3),
                "baseline_error": round(float((baseline - twin).mean() / twin.mean()), 4),
            }
        )
    with (args.results / "settlement.csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    table = {name: np.array([float(r[name]) for r in rows]) for name in rows[0]}
    print(f"{len(rows)} events, {table['truth'].mean() / 1e3:.1f} kW really given up on average\n")
    print("| Method | Average credit | Average error | Range of errors |")
    print("| --- | ---: | ---: | ---: |")
    for name, label in (("pjm", "PJM's rule"), ("monitor", "The monitor's")):
        error = table[name] / table["truth"] - 1
        print(
            f"| {label} | {table[name].mean() / 1e3:.1f} kW | {np.abs(error).mean():.1%} "
            f"| {error.min():+.0%} to {error.max():+.0%} |"
        )
    print("\n| Eastern time | Events | Really given up | PJM's rule | The monitor's |")
    print("| --- | ---: | ---: | ---: | ---: |")
    hour = np.array([datetime.fromtimestamp(t, EASTERN).hour for t in table["start"]])
    for first in range(0, 24, 6):
        now = (hour >= first) & (hour < first + 6)
        given = " | ".join(
            f"{table[k][now].mean() / 1e3:.0f} kW" for k in ("truth", "pjm", "monitor")
        )
        print(f"| {first:02}:00 to {first + 6:02}:00 | {now.sum()} | {given} |")
    print(f"\nBaseline against the twin: {np.abs(table['baseline_error']).mean():.1%} on average")


if __name__ == "__main__":
    main()
