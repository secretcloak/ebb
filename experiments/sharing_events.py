"""Compares a data center on its own with one that can send work to another data center.

    python experiments/sharing_events.py data/replays/azure-2024.ebbr build/sharing-events.csv

Two equal sites, each with 1,000 GPUs that answer recorded traffic, 1,024 that train, power
losses, cooling and a battery. The second one is three hours behind, like California behind New
York. The grid asks only the first one for less power, for an hour, at ten hours of five days. The
second one takes no work that would bring it above the highest power that it needs in these five
days without any event.
"""

from __future__ import annotations

import argparse
import csv
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from ebb._engine import (
    BatteryConfig,
    Building,
    BuildingConfig,
    FleetConfig,
    Replay,
    SiteConfig,
    TrainingJobConfig,
)
from ebb.group import GroupResult, run_group_event

CUTS = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6)
HOURS = (4.0, 14.5, 26.0, 38.5, 53.0, 62.5, 79.0, 88.0, 99.5, 110.0)
BEHIND = 3 * 3600
MINUTES = 60


def site(seed: int) -> SiteConfig:
    fleet = FleetConfig()
    fleet.seed = seed
    job = TrainingJobConfig()
    return SiteConfig(fleet, [job, job], BuildingConfig(), BatteryConfig(2.5e5, 2.5e5 * 900))


def highest_usual(path: Path) -> float:
    """The highest power of the site in five days without an event, in watts."""
    config = site(1)
    serving = np.loadtxt(path, delimiter=",", skiprows=1)[:, 1].max()
    machines = serving + sum(j.servers * j.hardware.watts(700) for j in config.training)
    assert config.building is not None
    return float(machines + Building.steady(config.building, machines).total)


def run(replay: Replay, most: float, cut: float, hour: float, share: bool) -> GroupResult:
    start = replay.common_start + round(hour * 3600)
    return run_group_event(
        replay,
        [site(1), site(2)],
        [start, start - BEHIND],
        [cut, None],
        MINUTES,
        share_work=share,
        most_watts=[most, most],
    )


def row(cut: float, hour: float, share: bool, most: float, r: GroupResult) -> dict[str, object]:
    asked, helper = r.sites
    assert asked.target is not None
    return {
        "cut": cut,
        "hour": hour,
        "share": int(share),
        "baseline": round(asked.baseline),
        "target": round(asked.target),
        "kept": int(asked.kept),
        "reached_after": asked.reached_after or "",
        "highest_interval": round(asked.highest_interval),
        "moved": r.moved,
        "training_gpu_hours": round(sum(s.training_gpu_seconds for s in r.sites) / 3600, 1),
        "waiting_gpu_hours": round(sum(s.waiting_gpu_seconds for s in r.sites) / 3600, 1),
        "postponed_gpu_hours": round(r.postponed_gpu_hours, 1),
        "all_urgent_total": round(r.urgent_total, 3),
        "all_standard_total": round(r.standard_total, 3),
        "asked_urgent_total": round(asked.urgent_total, 3),
        "helper_urgent_total": round(helper.urgent_total, 3),
        "helper_standard_total": round(helper.standard_total, 3),
        "helper_baseline": round(helper.baseline),
        "helper_average": round(float(helper.power.mean())),
        "helper_highest_minute": round(helper.highest_minute),
        "helper_limit": round(most),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--usual", type=Path, default=Path("data/twin/usual-power.csv"))
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()
    replay = Replay.parse(args.replay.read_bytes())
    most = highest_usual(args.usual)
    cases = [(cut, hour, share) for cut in CUTS for hour in HOURS for share in (False, True)]

    def one(case: tuple[float, float, bool]) -> dict[str, object]:
        cut, hour, share = case
        return row(cut, hour, share, most, run(replay, most, cut, hour, share))

    rows: list[dict[str, object]] = []
    with ThreadPoolExecutor(args.threads) as pool, args.output.open("w", newline="") as file:
        for made in pool.map(one, cases):
            if not rows:
                writer = csv.DictWriter(file, list(made), lineterminator="\n")
                writer.writeheader()
            writer.writerow(made)
            file.flush()
            rows.append(made)

    def number(value: dict[str, object], name: str) -> float:
        return float(str(value[name]))

    print("| Cut | Kept alone | Kept together | Postponed alone | Together | Slowest urgent |")
    print("| ---: | ---: | ---: | ---: | ---: | ---: |")
    for cut in CUTS:
        alone, together = ([r for r in rows if r["cut"] == cut and r["share"] == s] for s in (0, 1))
        kept = [sum(int(str(r["kept"])) for r in some) for some in (alone, together)]
        mean = [
            np.mean([number(r, "postponed_gpu_hours") for r in some]) for some in (alone, together)
        ]
        slow = max(number(r, "all_urgent_total") for r in together)
        print(
            f"| {cut:.0%} | {kept[0]} of {len(alone)} | {kept[1]} of {len(together)} "
            f"| {mean[0]:,.0f} | {mean[1]:,.0f} | {slow:.2f} |"
        )


if __name__ == "__main__":
    main()
