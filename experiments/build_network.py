"""Turns the public Illinois test network into the file that Ebb reads.

    pip install matpower zipcodes
    python experiments/build_network.py data/networks/illinois-200.json \\
        --solution tests/data/illinois-200-solution.json

The network and its load come from ACTIVSg200, which belongs to MATPOWER. It is synthetic: it looks
like a real one, but no line in it exists. Its substations have the names of real towns, so the
places on the map are those of the towns, taken from a public list of ZIP codes. Substations that
share a town are put in a small circle around it.
"""

from __future__ import annotations

import argparse
import json
import math
import re
from collections import defaultdict
from importlib.resources import files
from pathlib import Path

import numpy as np
import zipcodes

# Towns that the list writes in another way or does not have.
PLACES = {"BARTONVILLE": (40.650, -89.652), "MOUNT ZION": (39.771, -88.874)}
SAME_TOWN_KM = 2.5


def matrix(text: str, name: str) -> np.ndarray:
    found = re.search(rf"mpc\.{name} = \[(.*?)\];", text, re.S)
    assert found is not None
    return np.array([[float(x) for x in row.split()] for row in found[1].split(";") if row.strip()])


def names(text: str, name: str) -> list[str]:
    found = re.search(rf"mpc\.{name} = \{{(.*?)\}};", text, re.S)
    assert found is not None
    return re.findall(r"'([^']*)'", found[1])


def place(town: str) -> tuple[float, float]:
    if town in PLACES:
        return PLACES[town]
    found = [z for z in zipcodes.filter_by(city=town.title(), state="IL") if z["lat"]]
    where = np.array([(float(z["lat"]), float(z["long"])) for z in found])
    middle = np.median(where, axis=0)
    return float(middle[0]), float(middle[1])


def positions(stations: list[str]) -> dict[str, tuple[float, float]]:
    """Where the substations are. "PEORIA 9" is one of several in Peoria."""
    towns = defaultdict(list)
    for station in stations:
        towns[re.sub(r" \d+$", "", station)].append(station)
    result = {}
    for town, inside in towns.items():
        latitude, longitude = place(town)
        for i, station in enumerate(inside):
            angle = 2 * math.pi * i / len(inside)
            away = 0.0 if len(inside) == 1 else SAME_TOWN_KM * math.sqrt(len(inside)) / 111.0
            result[station] = (
                round(latitude + away * math.sin(angle), 4),
                round(longitude + away * math.cos(angle) / math.cos(math.radians(latitude)), 4),
            )
    return result


def loads(text: str) -> list[list[float]]:
    """Megawatts of every area in every hour of a year."""
    rows = re.findall(
        r"^\s*(\d+)\s+0\s+CT_TAREALOAD\s+(\d+)\s+\w+\s+CT_REP\s+([\d.]+);", text, re.M
    )
    hours: dict[int, dict[int, float]] = defaultdict(dict)
    for hour, area, megawatts in rows:
        hours[int(hour)][int(area)] = float(megawatts)
    areas = sorted(hours[1])
    return [[hours[hour][area] for area in areas] for hour in sorted(hours)]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--source", type=Path, help="the folder with MATPOWER's case files")
    parser.add_argument("--solution", type=Path, help="where to put the published power flow")
    args = parser.parse_args()
    source = args.source or Path(str(files("matpower"))) / "data"
    case = (source / "case_ACTIVSg200.m").read_text()
    bus, gen, branch, cost = (matrix(case, n) for n in ("bus", "gen", "branch", "gencost"))
    labels, fuels = names(case, "bus_name"), names(case, "genfuel")
    stations = [re.sub(r" \d+$", "", label) for label in labels]
    where = positions(list(dict.fromkeys(stations)))
    index = {int(number): i for i, number in enumerate(bus[:, 0])}
    assert (cost[:, 0] == 2).all() and (cost[:, 3] == 3).all()

    network = {
        "name": "ACTIVSg200, a synthetic network in central Illinois",
        "licence": "CC BY 4.0, A.B. Birchfield, T. Xu, K.M. Gegner, K.S. Shetye, T.J. Overbye",
        "base_mva": 100,
        "stations": [
            {"name": name.title(), "latitude": a, "longitude": b} for name, (a, b) in where.items()
        ],
        "buses": [
            {
                "station": list(where).index(stations[i]),
                "kilovolts": row[9],
                "area": int(row[10]),
                "megawatts": row[2],
                "megavars": row[3],
                "shunt_megawatts": row[4],
                "shunt_megavars": row[5],
            }
            for i, row in enumerate(bus)
        ],
        "branches": [
            {
                "from": index[int(row[0])],
                "to": index[int(row[1])],
                "r": row[2],
                "x": row[3],
                "b": row[4],
                "limit": row[5],
                "ratio": row[8] or 1.0,
                "shift": row[9],
            }
            for row in branch
            if row[10] > 0
        ],
        "generators": [
            {
                "bus": index[int(row[0])],
                "fuel": fuels[i],
                "most": row[8],
                "least": row[9],
                "most_megavars": row[3],
                "least_megavars": row[4],
                "voltage": row[5],
                "cost": [cost[i][4], cost[i][5], cost[i][6]],
                "megawatts": row[1] if row[7] > 0 else 0.0,
                "on": bool(row[7] > 0),
            }
            for i, row in enumerate(gen)
        ],
        "reference": int(np.flatnonzero(bus[:, 1] == 3)[0]),
        "area_load": loads((source / "scenarios_ACTIVSg200.m").read_text()),
    }
    if args.solution is not None:
        # The answer of another program, PowerWorld, which was published together with the case.
        solution = {
            "voltage": [row[7] for row in bus],
            "degrees": [row[8] for row in bus],
            "megawatts": [row[13] for row in branch if row[10] > 0],
        }
        args.solution.write_text(json.dumps(solution, separators=(",", ":")) + "\n")
    args.output.write_text(json.dumps(network, separators=(",", ":")) + "\n")
    print(
        f"{len(bus)} buses at {len(where)} substations, {len(network['branches'])} branches, "
        f"{len(gen)} generators, {len(network['area_load'])} hours"
    )


if __name__ == "__main__":
    main()
