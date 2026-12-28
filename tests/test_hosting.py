"""The same lines carry a larger data center if it cuts its power when one of them fails."""

from pathlib import Path

import numpy as np
import pytest
from ebb.hosting import AT_FIRST, CLOSE_ENOUGH, HOLDING, Planner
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
    assert firm.highest_after_cut <= 1 + CLOSE_ENOUGH
    assert flexible.highest_after_cut <= 1 + CLOSE_ENOUGH
    assert 1 < flexible.highest_at_first <= AT_FIRST * (1 + CLOSE_ENOUGH)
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


def test_every_substation_has_an_entrance(region: Region) -> None:
    for station in range(len(region.stations)):
        bus = region.entrance(station)
        assert region.station_of[bus] == station
        assert region.kilovolts[bus] > 100
