from pathlib import Path

from ebb._engine import Fleet, FleetConfig, Priority, Replay

REPLAY = Path(__file__).parent.parent / "data/replays/azure-2024.ebbr"


def test_a_thousand_gpus_serve_real_traffic_quickly_enough() -> None:
    replay = Replay.parse(REPLAY.read_bytes())
    fleet = Fleet(FleetConfig(), replay, replay.common_start + 12 * 3600)
    fleet.advance(120)
    fleet.clear_quality()
    watts = fleet.advance(300)
    assert 400_000 < watts < 750_000
    urgent = fleet.quality(Priority.URGENT)
    assert urgent.arrived > 40_000
    assert urgent.first_token.quantile(0.99) < 1.0


def test_a_twin_sees_the_same_future() -> None:
    replay = Replay.parse(REPLAY.read_bytes())
    fleet = Fleet(FleetConfig(), replay, replay.common_start)
    fleet.advance(30)
    twin = fleet.twin()
    assert fleet.advance(30) == twin.advance(30)
