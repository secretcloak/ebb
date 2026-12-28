"""Six data centers near each other bid to supply a cut for the grid.

    python experiments/market_events.py data/replays/azure-2024.ebbr build/market-offers.csv \\
        build/market-events.csv build/market-lies.csv

The sites differ in what they do and in what an hour of a GPU is worth to them. At ten hours of
five days the grid needs a tenth, a fifth or three tenths of the power that they use together, for
an hour. Every site offers what it expects a cut to cost, the cheapest offers win, and then each
site is simulated second by second with its own limit. The other half of the events asks every site
for the same share of its power instead.

At the end some sites ask for more or less than a cut costs them, to see if that pays.
"""

from __future__ import annotations

import argparse
import csv
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from ebb._engine import (
    BatteryConfig,
    Bid,
    BuildingConfig,
    FleetConfig,
    Payment,
    Replay,
    SiteConfig,
    TrainingJobConfig,
    clear,
)
from ebb.group import GroupResult, collect_bids, run_group_event
from ebb.market import JOULES_PER_KWH, exaggerate, offer

HOURS = (4.0, 14.5, 26.0, 38.5, 53.0, 62.5, 79.0, 88.0, 99.5, 110.0)
CUTS = (0.1, 0.2, 0.3)
MINUTES = 60
FACTORS = (0.25, 0.5, 0.75, 0.9, 1.0, 1.1, 1.25, 1.5, 2.0, 3.0, 5.0)
ELSEWHERE = 10.0  # Dollars for a kilowatt-hour that has to come from somewhere else.


@dataclass(frozen=True)
class Kind:
    name: str
    jobs: int  # Of 512 GPUs each.
    battery: bool
    dollars: float  # For an hour of one GPU.


KINDS = (
    Kind("answers only", 0, False, 3.0),
    Kind("answers, with a battery", 0, True, 5.0),
    Kind("answers and trains", 1, False, 4.0),
    Kind("trains a lot", 3, False, 2.5),
    Kind("trains a lot, urgently", 3, False, 6.0),
    Kind("trains, with a battery", 2, True, 3.5),
)


def site(kind: Kind, seed: int) -> SiteConfig:
    fleet = FleetConfig()
    fleet.seed = seed
    battery = BatteryConfig(2.5e5, 2.5e5 * 900) if kind.battery else None
    return SiteConfig(fleet, [TrainingJobConfig()] * kind.jobs, BuildingConfig(), battery)


SITES = [site(kind, i + 1) for i, kind in enumerate(KINDS)]


def dollars(result: GroupResult) -> list[float]:
    return [
        kind.dollars * (s.training_gpu_seconds + s.waiting_gpu_seconds) / 3600
        for kind, s in zip(KINDS, result.sites, strict=True)
    ]


def write(path: Path, rows: list[dict[str, object]]) -> None:
    with path.open("w", newline="") as file:
        writer = csv.DictWriter(file, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("offers", type=Path)
    parser.add_argument("events", type=Path)
    parser.add_argument("lies", type=Path)
    parser.add_argument("--threads", type=int, default=4)
    args = parser.parse_args()
    replay = Replay.parse(args.replay.read_bytes())
    elsewhere = ELSEWHERE * MINUTES * 60 / JOULES_PER_KWH  # For a watt through the event.

    def start(hour: float) -> int:
        return replay.common_start + round(hour * 3600)

    def offers_at(hour: float) -> list[list[Bid]]:
        bids = collect_bids(replay, SITES, [start(hour)] * len(SITES), MINUTES)
        return [offer(b, kind.dollars) for b, kind in zip(bids, KINDS, strict=True)]

    with ThreadPoolExecutor(args.threads) as pool:
        offers = dict(zip(HOURS, pool.map(offers_at, HOURS), strict=True))
    write(
        args.offers,
        [
            {
                "hour": hour,
                "site": kind.name,
                "watts": round(bid.watts),
                "dollars": round(bid.lost, 2),
            }
            for hour, all_sites in offers.items()
            for kind, bids in zip(KINDS, all_sites, strict=True)
            for bid in bids
        ],
    )

    def one(case: tuple[float, float, bool]) -> list[dict[str, object]]:
        cut, hour, market = case
        highest = [max(b.watts for b in bids) for bids in offers[hour]]
        needed = cut * sum(highest)
        sold = clear(needed, offers[hour], elsewhere, Payment.ONE_PRICE)
        fair = clear(needed, offers[hour], elsewhere, Payment.HARM)
        cuts = sold.cut if market else [cut * watts for watts in highest]
        limits = [w - c if c > 0 else None for w, c in zip(highest, cuts, strict=True)]
        result = run_group_event(
            replay,
            SITES,
            [start(hour)] * len(SITES),
            minutes=MINUTES,
            share_work=False,
            watts=limits,
        )
        cost = dollars(result)
        return [
            {
                "cut": cut,
                "hour": hour,
                "market": int(market),
                "site": kind.name,
                "usual": round(highest[i]),
                "gives": round(cuts[i]),
                "kept": int(result.sites[i].kept),
                "expected_dollars": round(
                    float(np.interp(-(highest[i] - cuts[i]), *_curve(offers[hour][i]))), 2
                ),
                "dollars": round(cost[i], 2),
                "one_price_paid": round(sold.paid[i], 2) if market else "",
                "harm_paid": round(fair.paid[i], 2) if market else "",
                "elsewhere": round(sold.elsewhere) if market else 0,
                "urgent_total": round(result.sites[i].urgent_total, 3),
            }
            for i, kind in enumerate(KINDS)
        ]

    cases = [(cut, hour, market) for cut in CUTS for hour in HOURS for market in (False, True)]
    with ThreadPoolExecutor(args.threads) as pool:
        rows = [row for made in pool.map(one, cases) for row in made]
    write(args.events, rows)

    def total(name: str, cut: float, market: bool) -> float:
        some = [r for r in rows if r["cut"] == cut and r["market"] == int(market)]
        return sum(float(str(r[name] or 0)) for r in some) / len(HOURS)

    print("| Cut | Same share for all | Market | Kept | Paid with one price | Paid for the harm |")
    print("| ---: " * 6 + "|")
    for cut in CUTS:
        some = [r for r in rows if r["cut"] == cut and r["market"]]
        kept = sum(int(str(r["kept"])) for r in some)
        print(
            f"| {cut:.0%} | ${total('dollars', cut, False):,.0f} "
            f"| ${total('dollars', cut, True):,.0f} | {kept} of {len(some)} "
            f"| ${total('one_price_paid', cut, True):,.0f} "
            f"| ${total('harm_paid', cut, True):,.0f} |"
        )

    lies: list[dict[str, object]] = []
    groups = [(i,) for i in range(len(KINDS))] + [(2, 3), (3, 4), (3, 5)]
    for payment in (Payment.ONE_PRICE, Payment.HARM):
        for who in groups:
            for cut in CUTS:
                for factor in FACTORS:
                    made = [
                        exaggerate(
                            offers[hour],
                            who,
                            factor,
                            cut * sum(max(b.watts for b in bids) for bids in offers[hour]),
                            elsewhere,
                            payment,
                        )
                        for hour in HOURS
                    ]
                    lies.append(
                        {
                            "payment": payment.name.lower(),
                            "sites": " + ".join(KINDS[i].name for i in who),
                            "cut": cut,
                            "factor": factor,
                            "gain": round(float(np.mean([m.gain for m in made])), 2),
                            "grid_pays": round(float(np.mean([m.grid_pays for m in made])), 2),
                        }
                    )
    write(args.lies, lies)


def _curve(bids: list[Bid]) -> tuple[list[float], list[float]]:
    ordered = sorted(bids, key=lambda b: -b.watts)
    return [-b.watts for b in ordered], [b.lost for b in ordered]


if __name__ == "__main__":
    main()
