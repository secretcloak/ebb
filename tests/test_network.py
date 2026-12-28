"""The solver for the flow of power agrees with the published solution of the test network."""

import json
from pathlib import Path

import numpy as np
import pytest
from ebb._engine import Network
from ebb.network import Region, read

ROOT = Path(__file__).parents[1]
SOLUTION = json.loads((ROOT / "tests/data/illinois-200-solution.json").read_text())


@pytest.fixture(scope="module")
def region() -> Region:
    return read(ROOT / "data/networks/illinois-200.json")


def test_it_finds_the_published_solution(region: Region) -> None:
    flow = region.network().flow([plant.usual for plant in region.plants])
    assert flow.solved
    assert flow.voltage == pytest.approx(SOLUTION["voltage"], abs=5e-5)
    apart = np.degrees(flow.angle) - SOLUTION["degrees"]
    assert np.ptp(apart) < 0.002  # Only differences between angles mean anything.
    assert flow.megawatts == pytest.approx(SOLUTION["megawatts"], abs=0.02)


def test_shares_foretell_what_a_failure_does(region: Region) -> None:
    generation = [plant.usual for plant in region.plants]
    network = region.network()
    before = np.array(network.flow(generation).megawatts)
    busy = [int(i) for i in np.argsort(-abs(before)) if network.outage_shares(int(i))][:20]
    for out in busy:
        expected = before + np.array(network.outage_shares(out)) * before[out]
        network.set_in_service(out, False)
        after = network.flow(generation)
        network.set_in_service(out, True)
        assert after.solved
        assert abs(expected - after.megawatts).max() < 0.05 * abs(before[out])


def test_sensitivity_foretells_what_more_demand_does(region: Region) -> None:
    generation = [plant.usual for plant in region.plants]
    network = region.network()
    shares = [
        g.most if p > 0 else 0 for g, p in zip(region.config.generators, generation, strict=True)
    ]
    bus = 100
    more = np.array(network.sensitivity(bus, shares))
    before = np.array(network.flow(generation).megawatts)
    usual = region.config.buses[bus]
    network.set_demand(bus, usual.megawatts + 20, usual.megavars)
    after = np.array(network.flow(generation).megawatts)
    assert abs(after - before - 20 * more).max() < 0.5


def test_the_load_of_an_hour_adds_up(region: Region) -> None:
    hottest = int(region.area_load.sum(axis=1).argmax())
    load = region.load(hottest)
    assert load[:, 0].sum() == pytest.approx(region.area_load[hottest].sum())
    assert load.shape == (200, 2)


def test_a_line_that_is_the_only_way_cannot_fail(region: Region) -> None:
    network: Network = region.network()
    only = [i for i in range(len(region.config.branches)) if not network.outage_shares(i)]
    assert only
    with pytest.raises(ValueError, match="cut a part off"):
        network.set_in_service(only[0], False)
    assert region.branch_name(only[0])
