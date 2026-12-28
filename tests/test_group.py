from pathlib import Path

import pytest
from ebb._engine import FleetConfig, Replay, SiteConfig
from ebb.group import run_group_event


@pytest.fixture(scope="module")
def replay() -> Replay:
    path = Path(__file__).parents[1] / "data/replays/azure-2024.ebbr"
    return Replay.parse(path.read_bytes())


def site(seed: int) -> SiteConfig:
    fleet = FleetConfig()
    fleet.servers = 40
    fleet.traffic_scale = 0.32 * fleet.traffic_scale
    fleet.seed = seed
    return SiteConfig(fleet)


def test_another_site_does_what_would_have_to_wait(replay: Replay) -> None:
    start = replay.common_start + 30 * 3600
    sites, starts = [site(1), site(2)], [start, start - 3 * 3600]
    alone, helped = (
        run_group_event(replay, sites, starts, [0.15, None], minutes=20, share_work=share)
        for share in (False, True)
    )
    for result in (alone, helped):
        assert result.sites[0].kept
        assert result.sites[1].target is None
        assert result.urgent_total < 1.3
    assert alone.moved == 0
    assert helped.moved > 1000
    assert helped.postponed_gpu_hours < 0.5 * alone.postponed_gpu_hours


def test_the_others_make_up_for_a_site_that_does_not_answer(replay: Replay) -> None:
    start = replay.common_start + 30 * 3600
    sites, starts = [site(i) for i in range(3)], [start, start - 3600, start - 7200]
    usual = run_group_event(replay, sites, starts, [None] * 3, minutes=15)
    limit = 0.88 * float(usual.power.mean())
    result = run_group_event(replay, sites, starts, minutes=15, together=limit, cut_off=[1])
    assert result.highest_interval <= limit
    assert result.sites[1].power.mean() == pytest.approx(usual.sites[1].power.mean(), rel=0.01)


def test_the_parts_of_the_power_are_what_the_site_uses(replay: Replay) -> None:
    start = replay.common_start + 30 * 3600
    result = run_group_event(replay, [site(1)], [start], [0.15], minutes=10)
    only = result.sites[0]
    assert len(only.serving) == len(only.power)
    assert only.serving + only.training + only.battery == pytest.approx(only.power)
