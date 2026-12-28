"""A test network for the power grid around a data center.

``data/networks/illinois-200.json`` is a synthetic network with 200 buses, published for research.
It looks like the one of a real region, but no line in it exists.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import numpy.typing as npt

from ebb._engine import Branch, Bus, Generator, Network, NetworkConfig


@dataclass(frozen=True)
class Station:
    name: str
    latitude: float
    longitude: float


@dataclass(frozen=True)
class Plant:
    """What a generator is and costs."""

    fuel: str
    most: float
    least: float
    cost: tuple[float, float, float]  # In dollars an hour, for the square of the megawatts first.
    usual: float  # Megawatts in the published case.


@dataclass(frozen=True)
class Region:
    """A network together with the places, power plants and load around it."""

    config: NetworkConfig
    stations: tuple[Station, ...]
    station_of: tuple[int, ...]  # Of every bus.
    kilovolts: tuple[float, ...]
    plants: tuple[Plant, ...]
    area_of: npt.NDArray[np.int64]  # Of every bus.
    area_load: npt.NDArray[np.float64]  # Megawatts for every hour of a year and every area.

    def branch_name(self, branch: int) -> str:
        ends = self.config.branches[branch]
        names = [self.stations[self.station_of[bus]].name for bus in (ends.start, ends.end)]
        return " to ".join(dict.fromkeys(names))

    def entrance(self, station: int) -> int:
        """The bus of a substation at which a data center would be connected."""
        ends = [bus for branch in self.config.branches for bus in (branch.start, branch.end)]
        inside = [bus for bus, at in enumerate(self.station_of) if at == station]
        return max(inside, key=lambda bus: (self.kilovolts[bus], ends.count(bus)))

    def settings(self) -> NetworkConfig:
        """A copy of the network that can be changed."""
        copy = NetworkConfig()
        for name in ("base_mva", "reference", "buses", "branches", "generators"):
            setattr(copy, name, getattr(self.config, name))
        return copy

    def network(self) -> Network:
        return Network(self.config)

    def load(self, hour: int) -> npt.NDArray[np.float64]:
        """Megawatts and megavars of every bus in this hour of the year."""
        usual = np.array([(bus.megawatts, bus.megavars) for bus in self.config.buses])
        areas = np.unique(self.area_of)
        in_area = np.array([usual[self.area_of == area, 0].sum() for area in areas])
        scale = self.area_load[hour] / in_area
        load: npt.NDArray[np.float64] = usual * scale[np.searchsorted(areas, self.area_of), None]
        return load


def read(path: Path) -> Region:
    table = json.loads(path.read_text(encoding="utf-8"))
    config = NetworkConfig()
    config.base_mva = table["base_mva"]
    config.reference = table["reference"]
    config.buses = [
        Bus(b["megawatts"], b["megavars"], b["shunt_megawatts"], b["shunt_megavars"])
        for b in table["buses"]
    ]
    config.branches = [
        Branch(b["from"], b["to"], b["r"], b["x"], b["b"], b["ratio"], b["limit"])
        for b in table["branches"]
    ]
    config.generators = [
        Generator(g["bus"], g["voltage"], g["most"], g["most_megavars"], g["least_megavars"])
        for g in table["generators"]
    ]
    return Region(
        config=config,
        stations=tuple(Station(**station) for station in table["stations"]),
        station_of=tuple(bus["station"] for bus in table["buses"]),
        kilovolts=tuple(bus["kilovolts"] for bus in table["buses"]),
        plants=tuple(
            Plant(g["fuel"], g["most"], g["least"], tuple(g["cost"]), g["megawatts"])
            for g in table["generators"]
        ),
        area_of=np.array([bus["area"] for bus in table["buses"]]),
        area_load=np.array(table["area_load"]),
    )
