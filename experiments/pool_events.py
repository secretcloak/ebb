"""One promise for four data centers, against four separate ones.

    python experiments/pool_events.py data/replays/azure-2024.ebbr data/twin/deepest-cut.csv \\
        build/pool-promises.csv build/pool-events.csv

Four fleets of 1,000 GPUs answer the same recorded week of traffic, each by the clock of its own
time zone: New York, California, London and Mumbai. Every hour they promise a cut for the hour after
the next one, together and separately, with 95% confidence, and with different probabilities that a
site does not answer at all.

Then some of these promises are carried out in the simulator, second by second, once with all sites
and once without one of them.
"""

from __future__ import annotations

import argparse
import csv
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from ebb._engine import FleetConfig, Replay, SiteConfig
from ebb.forecast import STEP, recorded_load
from ebb.group import GroupResult, run_group_event
from ebb.pool import Member, Pool, PoolPromise
from ebb.promise import HOUR, PowerModel, PromiseEngine, Service

BEHIND = (0, 3 * HOUR, -5 * HOUR, -9 * HOUR)
FAILING = (0.0, 0.01, 0.02, 0.03, 0.05)
LEARN = 40  # Hours of the pool's past before the first promise.
SECONDS = HOUR
EVERY = 4  # Hours between two simulated events.


def write(path: Path, rows: list[dict[str, object]]) -> None:
    with path.open("w", newline="") as file:
        writer = csv.DictWriter(file, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def compare(members: list[Member], hours: range, failing: float) -> list[dict[str, object]]:
    """Promises at every hour, and how likely they are to be kept."""
    pool = Pool(members, failing)
    alone = [Pool([member], failing) for member in members]
    rows: list[dict[str, object]] = []

    def kept(one: Pool, promise: PoolPromise | None, start: int) -> float:
        possible = one.failures()
        return sum(
            p
            for failed, p in possible
            if not promise or one.level(start, SECONDS, failed) <= promise.watts
        )

    for now in hours:
        together = pool.promise(now, SECONDS)
        separate = [one.promise(now, SECONDS) for one in alone]
        start = now + HOUR
        usual = sum(float(m.without_cut(start, SECONDS).mean()) for m in members)
        limits = [
            promise.watts if promise else float(member.without_cut(start, SECONDS).max())
            for promise, member in zip(separate, members, strict=True)
        ]
        whole = [p for f, p in pool.failures() if pool.level(start, SECONDS, f) <= sum(limits)]
        each = [kept(one, p, start) for one, p in zip(alone, separate, strict=True)]
        rows.append(
            {
                "failing": failing,
                "start": start,
                "usual": round(usual),
                "perfect_cut": round(usual - pool.level(start, SECONDS)),
                "together_cut": round(together.cut) if together else 0,
                "separate_cut": round(sum(p.cut for p in separate if p)),
                "together_kept": round(kept(pool, together, start), 4),
                "separate_each_kept": round(sum(each) / len(each), 4),
                "separate_sum_kept": round(sum(whole), 4),
            }
        )
    return rows


def event(replay: Replay, start: int, watts: float, missing: int | None) -> GroupResult:
    fleets = [FleetConfig() for _ in BEHIND]
    for i, fleet in enumerate(fleets):
        fleet.seed = i + 1
    return run_group_event(
        replay,
        [SiteConfig(fleet) for fleet in fleets],
        [start - behind for behind in BEHIND],
        minutes=SECONDS // 60,
        together=watts,
        cut_off=() if missing is None else (missing,),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("held", type=Path)
    parser.add_argument("promises", type=Path)
    parser.add_argument("events", type=Path)
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()
    replay = Replay.parse(args.replay.read_bytes())
    held = np.loadtxt(args.held, delimiter=",", skiprows=1)
    first, last = int(held[0, 0]), int(held[0, 0]) + STEP * len(held)
    services = [Service(s.mix, recorded_load(s, replay.bin_seconds)) for s in replay.services]
    model = PowerModel(FleetConfig())
    engine = PromiseEngine(model, services, held[:, 1], first)
    usual, _ = model.watts([Service(s.mix, s.load.between(first, last)) for s in services])
    members = [Member(engine, usual, first, behind) for behind in BEHIND]
    begin = Pool(members).first_window() + LEARN * HOUR
    hours = range(begin, last + min(BEHIND) - HOUR - SECONDS + 1, HOUR)

    rows = [row for failing in FAILING for row in compare(members, hours, failing)]
    write(args.promises, rows)
    print(f"{len(hours)} promises, made every hour\n")
    print("| A site fails | Together | Separately | Kept together | Kept, each | Kept, their sum |")
    print("| ---: " * 6 + "|")
    for failing in FAILING:
        some = [row for row in rows if row["failing"] == failing]

        def mean(name: str, some: list[dict[str, object]] = some) -> float:
            return float(np.mean([float(str(row[name])) for row in some]))

        print(
            f"| {failing:.0%} | {mean('together_cut') / 1e3:.0f} kW "
            f"| {mean('separate_cut') / 1e3:.0f} kW | {mean('together_kept'):.1%} "
            f"| {mean('separate_each_kept'):.1%} | {mean('separate_sum_kept'):.1%} |"
        )

    ready = Pool(members, spare=1)
    missing_one = [
        (p, max(ready.level(p.start, SECONDS, (i,)) for i in range(len(members))))
        for p in (ready.promise(now, SECONDS) for now in hours)
        if p
    ]
    print(
        f"\nWith any one site missing: {np.mean([p.cut for p, _ in missing_one]) / 1e3:.0f} kW, "
        f"kept {np.mean([level <= p.watts for p, level in missing_one]):.1%}"
    )

    cases: list[tuple[int, float, float, int | None]] = []
    for k, now in enumerate(hours[::EVERY]):
        for spare, missing in ((0, None), (1, k % len(BEHIND))):
            promise = Pool(members, spare=spare).promise(now, SECONDS)
            assert promise is not None
            cases.append((promise.start, promise.watts, promise.usual_watts, missing))

    def one(case: tuple[int, float, float, int | None]) -> dict[str, object]:
        start, watts, before, missing = case
        r = event(replay, start, watts, missing)
        return {
            "start": start,
            "missing_site": "" if missing is None else missing + 1,
            "usual": round(before),
            "promised": round(watts),
            "highest_interval": round(r.highest_interval),
            "kept": int(r.highest_interval <= watts),
            "average": round(float(r.power[60:].mean())),
            "urgent_total": round(r.urgent_total, 3),
            "slowest_site_urgent": round(max(s.urgent_total for s in r.sites), 3),
            "standard_total": round(r.standard_total, 3),
            "waiting_gpu_hours": round(r.postponed_gpu_hours, 1),
        }

    with ThreadPoolExecutor(args.threads) as threads:
        events = list(threads.map(one, cases))
    write(args.events, events)
    for name, some in (
        ("all sites", [e for e in events if not e["missing_site"]]),
        ("one site missing", [e for e in events if e["missing_site"]]),
    ):
        kept = sum(int(str(e["kept"])) for e in some)
        slowest = max(float(str(e["slowest_site_urgent"])) for e in some)
        print(f"\n{name}: {kept} of {len(some)} kept, slowest 1% of urgent requests {slowest:.2f}x")


if __name__ == "__main__":
    main()
