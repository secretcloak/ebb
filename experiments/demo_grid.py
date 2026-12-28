"""Writes the grid of the browser demo: the test network in its hour with the highest demand.

    pip install -e ".[network]"
    python experiments/demo_grid.py data/networks/illinois-200.json web/data/grid.json

A data center in Springfield is as large as the network can carry if it can cut a fifth of its
power. The power plants are set so that every single line may fail.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from ebb.hosting import HOLDING, REACTIVE, SUPPORT, Planner
from ebb.network import read

PLACE = "Springfield 1"
CUT = 0.2


def grid(path: Path) -> dict[str, object]:
    region = read(path)
    table = json.loads(path.read_text(encoding="utf-8"))
    station = [s.name for s in region.stations].index(PLACE)
    peak = int(region.area_load.sum(axis=1).argmax())
    planner = Planner(region, peak, region.entrance(station))
    alone, schedule = planner.plan(), planner.plan(CUT)
    assert alone is not None and schedule is not None
    generators = [
        [
            g["bus"],
            g["voltage"],
            round(given, 4),
            g["most"],
            g["most_megavars"],
            g["least_megavars"],
        ]
        for g, given in zip(table["generators"], schedule.generation, strict=True)
    ]
    # The equipment of the data center that holds the voltage.
    generators.append([planner.bus, 1.0, HOLDING, 0.0, SUPPORT, -SUPPORT])
    return {
        "name": table["name"],
        "licence": table["licence"],
        "stations": [[s.name, s.latitude, s.longitude] for s in region.stations],
        "station_of": region.station_of,
        "center": {
            "station": station,
            "bus": planner.bus,
            "megawatts": round(schedule.megawatts, 1),
            "without_ebb": round(alone.megawatts, 1),
            "megavars_each": REACTIVE,
            "cut": CUT,
        },
        "base_mva": table["base_mva"],
        "reference": table["reference"],
        # Megawatts and megavars that a bus takes, and those of its shunt.
        "buses": [
            [round(float(p), 4), round(float(q), 4), b["shunt_megawatts"], b["shunt_megavars"]]
            for (p, q), b in zip(planner.load, table["buses"], strict=True)
        ],
        "branches": [
            [b[name] for name in ("from", "to", "r", "x", "b", "ratio", "limit")]
            for b in table["branches"]
        ],
        # Bus, voltage, megawatts now, most megawatts, most and least megavars.
        "generators": generators,
        "fuels": [plant.fuel for plant in region.plants],
        # Without the others, a part of the network would be cut off.
        "may_fail": planner.failures,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("network", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    table = grid(args.network)
    lines = [f'"{name}": {json.dumps(value)}' for name, value in table.items()]
    args.output.write_text("{\n" + ",\n".join(lines) + "\n}\n", encoding="utf-8")


if __name__ == "__main__":
    main()
