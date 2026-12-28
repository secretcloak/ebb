"""Promises, then runs the grid event with the controller, for hundreds of windows of real traffic.

    python experiments/grid_events.py run data/replays/azure-2024.ebbr data/twin/deepest-cut.csv \\
        data/results                          # half an hour on four cores
    python experiments/grid_events.py report data/results

Every promise is made an hour before its window and sees only the past. The event then starts with
the window, lasts all of it, and is followed by up to an hour of recovery. A twin without the event
serves the same requests. ``grid-events.csv`` has a line for each event, and
``grid-events-power.csv`` the power in every five minutes of it, with and without the event.
"""

from __future__ import annotations

import argparse
import csv
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np
from ebb._engine import FleetConfig, Replay
from ebb.events import METERING_SECONDS, EventResult, run_event
from ebb.forecast import STEP, recorded_load
from ebb.promise import HOUR, PowerModel, Promise, PromiseEngine, Service

# Minutes of an event, and hours between two of them. Long events overlap more and take longer.
WINDOWS = {30: 1, 60: 1, 120: 2, 240: 4}
RECOVERY = 30


def promises(engine: PromiseEngine, last: int, windows: list[int]) -> list[Promise]:
    made = []
    for minutes in windows:
        end = last - HOUR - 60 * (minutes + RECOVERY)
        for now in range(engine.first_forecast(), end + 1, WINDOWS[minutes] * HOUR):
            promise = engine.promise(now, 60 * minutes)
            if promise is not None:
                made.append(promise)
    return made


def row(promise: Promise, result: EventResult, possible: float) -> dict[str, object]:
    return {
        "start": promise.start,
        "minutes": promise.seconds // 60,
        "promised": round(promise.watts),
        "usual": round(float(result.twin_power[: promise.seconds].mean())),
        "reached_after": result.reached_after or "",
        "highest_interval": round(result.highest_interval),
        "average": round(result.average),
        "shortfall": round(result.shortfall),
        "urgent_first_token": round(result.urgent_first_token, 3),
        "urgent_total": round(result.urgent_total, 3),
        "standard_total": round(result.standard_total, 3),
        "held": result.held,
        "longest_hold": round(result.longest_hold),
        "peak_before": round(result.highest_minute_before),
        "peak_after": round(result.highest_minute_after),
        "twin_peak_after": round(result.highest_minute_after_twin),
        "possible": round(possible),
        "kept": int(result.kept),
    }


def run(args: argparse.Namespace) -> None:
    replay = Replay.parse(args.replay.read_bytes())
    held = np.loadtxt(args.held, delimiter=",", skiprows=1)
    services = [Service(s.mix, recorded_load(s, replay.bin_seconds)) for s in replay.services]
    engine = PromiseEngine(PowerModel(FleetConfig()), services, held[:, 1], int(held[0, 0]))
    # Longest first, so that the threads finish together.
    made = sorted(promises(engine, int(held[-1, 0]) + STEP, args.minutes), key=lambda p: -p.seconds)

    def play(promise: Promise) -> tuple[dict[str, object], list[tuple[int, ...]]]:
        minutes = promise.seconds // 60
        result = run_event(replay, promise.start, None, minutes, RECOVERY, watts=promise.watts)
        ours, twin = (
            np.rint(power[: promise.seconds].reshape(-1, METERING_SECONDS).mean(axis=1)).astype(int)
            for power in (result.power, result.twin_power)
        )
        power = [
            (minutes, promise.start, promise.start + i * METERING_SECONDS, int(a), int(b))
            for i, (a, b) in enumerate(zip(ours, twin, strict=True))
        ]
        possible = engine.lowest_level(promise.start, promise.seconds)
        return row(promise, result, possible), power

    args.results.mkdir(parents=True, exist_ok=True)
    rows, power = [], []
    with ThreadPoolExecutor(args.threads) as pool:
        for done, future in enumerate(as_completed([pool.submit(play, p) for p in made]), 1):
            rows.append(future.result()[0])
            power += future.result()[1]
            print(f"\r{done} of {len(made)} events", end="", flush=True)
    rows.sort(key=lambda r: (r["minutes"], r["start"]))
    with (args.results / "grid-events.csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    with (args.results / "grid-events-power.csv").open("w", newline="") as file:
        lines = csv.writer(file, lineterminator="\n")
        lines.writerow(("minutes", "start", "time", "watts", "watts_without_event"))
        lines.writerows(sorted(power))
    print()


def rebound(row: dict[str, float]) -> float:
    """The highest minute afterwards, against the highest one before or without the event."""
    return row["peak_after"] / max(row["peak_before"], row["twin_peak_after"]) - 1


def report(args: argparse.Namespace) -> None:
    with (args.results / "grid-events.csv").open() as file:
        rows = [{k: float(v or "nan") for k, v in r.items()} for r in csv.DictReader(file)]
    print(
        "| Window | Events | Kept | Slowest to respond | Average cut | Share of perfect "
        "| Urgent slowdown, worst | Peak afterwards, worst |"
    )
    print("| ---: " * 8 + "|")
    for minutes in [*sorted({r["minutes"] for r in rows}), None]:
        group = [r for r in rows if minutes is None or r["minutes"] == minutes]
        kept = sum(r["kept"] for r in group)
        cut = sum(r["usual"] - r["promised"] for r in group)
        possible = sum(r["usual"] - r["possible"] for r in group)
        reached = [r["reached_after"] for r in group]
        never = int(np.isnan(reached).sum())
        slowest = f"{np.nanmax(reached):.0f} s" + (f", {never} never" if never else "")
        print(
            f"| {'All' if minutes is None else f'{minutes:.0f} min'} | {len(group)} "
            f"| {kept:.0f} ({kept / len(group):.1%}) | {slowest} "
            f"| {cut / len(group) / 1e3:.0f} kW ({cut / sum(r['usual'] for r in group):.0%}) "
            f"| {cut / possible:.0%} | {max(r['urgent_total'] for r in group):.2f}x "
            f"| {max(rebound(r) for r in group):+.1%} |"
        )
    print("\nEvents that were not kept:\n")
    for r in rows:
        if not r["kept"]:
            hour = np.datetime64(int(r["start"]), "s")
            print(
                f"- {hour}, {r['minutes']:.0f} min: promised {r['promised'] / 1e3:.1f} kW, highest "
                f"five minutes {r['highest_interval'] / 1e3:.1f} kW, reached after "
                f"{r['reached_after']:.0f} s, reported short by {r['shortfall'] / 1e3:.1f} kW"
            )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(required=True)
    runner = actions.add_parser("run")
    runner.add_argument("replay", type=Path)
    runner.add_argument("held", type=Path)
    runner.add_argument("results", type=Path)
    runner.add_argument("--threads", type=int, default=4)
    runner.add_argument(
        "--minutes", type=int, nargs="+", choices=list(WINDOWS), default=list(WINDOWS)
    )
    runner.set_defaults(action=run)
    reporter = actions.add_parser("report")
    reporter.add_argument("results", type=Path)
    reporter.set_defaults(action=report)
    args = parser.parse_args()
    args.action(args)


if __name__ == "__main__":
    main()
