"""The same lines carry a larger data center if it cuts its power when one of them fails."""

import json
from pathlib import Path

import numpy as np
import pytest
from ebb._engine import Branch, Bus, Generator, Network, NetworkConfig
from ebb.hosting import AT_FIRST, HOLDING, Planner
from ebb.network import Region, read


@pytest.fixture(scope="module")
def region() -> Region:
    return read(Path(__file__).parents[1] / "data/networks/illinois-200.json")


@pytest.fixture(scope="module")
def planner(region: Region) -> Planner:
    station = [s.name for s in region.stations].index("Creve Coeur")
    hottest = int(region.area_load.sum(axis=1).argmax())
    return Planner(region, hottest, region.entrance(station))


def test_a_center_that_can_cut_may_be_larger(planner: Planner) -> None:
    firm, flexible = planner.plan(), planner.plan(0.3)
    assert firm is not None and flexible is not None
    assert flexible.megawatts > 1.1 * firm.megawatts
    assert firm.highest_after_cut <= 1
    assert flexible.highest_after_cut <= 1
    assert 1 < flexible.highest_at_first <= AT_FIRST
    # Without the cut, a line would stay overloaded. That is the whole point.
    highest = max(
        float((np.array(failure.at_first.mva) / planner.limit).max())
        for failure in planner.fail_each(flexible)
    )
    assert highest > 1.02


def test_the_generation_is_right(planner: Planner) -> None:
    schedule = planner.plan(0.3, megawatts=100)
    assert schedule is not None and schedule.megawatts == 100
    planner.draw(100)
    flow = planner.network.flow([*schedule.generation, HOLDING])
    assert flow.solved
    # What the plants were told and what they give differ only by the error in the losses.
    assert sum(schedule.generation) == pytest.approx(sum(flow.generation), rel=0.01)
    assert planner.plan(megawatts=5_000) is None


def test_a_smaller_center_fits_where_a_larger_one_does(region: Region) -> None:
    # A line here carries much reactive power, of which the linear model knows nothing.
    station = [s.name for s in region.stations].index("Bement")
    hottest = int(region.area_load.sum(axis=1).argmax())
    planner = Planner(region, hottest, region.entrance(station))
    for megawatts in (160, 92.2, 60):
        assert planner.plan(megawatts=megawatts) is not None


def test_the_largest_center_is_not_just_the_first_one_found(region: Region) -> None:
    station = [s.name for s in region.stations].index("Springfield 3")
    hottest = int(region.area_load.sum(axis=1).argmax())
    planner = Planner(region, hottest, region.entrance(station))
    largest = planner.plan()
    assert largest is not None and planner.plan(megawatts=130) is not None
    assert largest.megawatts >= 130


def test_every_substation_has_an_entrance(region: Region) -> None:
    for station in range(len(region.stations)):
        bus = region.entrance(station)
        assert region.station_of[bus] == station
        assert region.kilovolts[bus] > 100


def test_the_grid_of_the_demo_is_safe_with_a_cut_and_not_without() -> None:
    table = json.loads((Path(__file__).parents[1] / "web/data/grid.json").read_text())
    config = NetworkConfig()
    config.base_mva, config.reference = table["base_mva"], table["reference"]
    config.buses = [Bus(*bus) for bus in table["buses"]]
    config.branches = [Branch(*branch) for branch in table["branches"]]
    config.generators = [
        Generator(bus, voltage, most, up, down)
        for bus, voltage, _, most, up, down in table["generators"]
    ]
    generation = [given for _, _, given, _, _, _ in table["generators"]]
    limit = np.array([branch.limit for branch in config.branches])
    network, center = Network(config), table["center"]
    own, reactive = table["buses"][center["bus"]][:2]

    def highest(megawatts: float) -> float:
        network.set_demand(
            center["bus"], own + megawatts, reactive + center["megavars_each"] * megawatts
        )
        flow = network.flow(generation)
        assert flow.solved
        return float((np.array(flow.mva) / limit).max())

    full, less = center["megawatts"], center["megawatts"] * (1 - center["cut"])
    assert full > 1.2 * center["without_ebb"]
    assert highest(full) <= 1
    at_first, after_cut = [], []
    for branch in table["may_fail"]:
        network.set_in_service(branch, False)
        at_first.append(highest(full))
        after_cut.append(highest(less))
        network.set_in_service(branch, True)
    assert sum(load > 1 for load in at_first) == 10
    assert max(at_first) <= AT_FIRST
    assert max(after_cut) <= 1
