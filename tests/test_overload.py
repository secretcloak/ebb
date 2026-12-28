"""A cut ends an overload that would otherwise stay."""

from pathlib import Path

import numpy as np
import pytest
from ebb.hosting import AT_FIRST, Planner, Schedule
from ebb.network import read
from ebb.overload import fail


@pytest.fixture(scope="module")
def planned() -> tuple[Planner, Schedule]:
    region = read(Path(__file__).parents[1] / "data/networks/illinois-200.json")
    station = [s.name for s in region.stations].index("Creve Coeur")
    planner = Planner(region, int(region.area_load.sum(axis=1).argmax()), region.entrance(station))
    schedule = planner.plan(0.3)
    assert schedule is not None
    return planner, schedule


def test_a_cut_ends_every_overload(planned: tuple[Planner, Schedule]) -> None:
    planner, schedule = planned
    cut = np.where(np.arange(300) < 20, 1.0, 1 - schedule.cut)
    ever = 0
    for branch in planner.failures[::6]:
        answered = fail(planner, schedule, branch, cut, delay=5)
        assert answered.solved
        assert answered.highest.max() <= AT_FIRST
        assert answered.seconds_above() in (0, 25)
        ever += answered.highest.max() > 1
    assert planner.network.in_service(planner.failures[0])
    # And without it, the worst one stays for as long as nobody does anything else.
    worst = max(
        planner.fail_each(schedule), key=lambda f: max(np.array(f.at_first.mva) / planner.limit)
    )
    assert worst.branch is not None
    ignored = fail(planner, schedule, worst.branch, np.ones(300))
    assert ignored.seconds_above(1.02) == pytest.approx(300, abs=10)
    answered = fail(planner, schedule, worst.branch, cut)
    assert answered.seconds_above() == 20


def test_a_voltage_that_collapses_is_not_a_safe_line(planned: tuple[Planner, Schedule]) -> None:
    planner, schedule = planned
    collapsed = fail(planner, schedule, planner.failures[0], np.full(3, 20.0))
    assert not collapsed.solved
    assert collapsed.seconds_above() == 2
