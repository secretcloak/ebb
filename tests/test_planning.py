"""Planning the whole event loses less work than looking only at this moment."""

import asyncio
from pathlib import Path

import pytest
from ebb._engine import BatteryConfig, BuildingConfig, Phase, Replay, TrainingJobConfig
from ebb.events import EventResult, run_event
from ebb.forecast import work_ahead
from ebb.gateway.config import AgreedSlowdown, BatterySettings, parse
from gateway_rig import rig, until

REPLAY = Path(__file__).parents[1] / "data/replays/azure-2024.ebbr"


def test_a_plan_loses_less_work_for_the_same_cut() -> None:
    replay = Replay.parse(REPLAY.read_bytes())
    start = replay.common_start + 53 * 3600

    def run(plan: bool) -> EventResult:
        job = TrainingJobConfig()
        battery = BatteryConfig(2.5e5, 2.5e5 * 900)
        building = BuildingConfig()
        return run_event(
            replay,
            start,
            0.2,
            20,
            0,
            training=[job, job],
            building=building,
            battery=battery,
            plan_ahead=plan,
        )

    def lost(result: EventResult) -> float:
        return 512 * sum(result.training_delay) + result.waiting_gpu_seconds

    simple, planned = run(False), run(True)
    assert simple.kept and planned.kept
    assert lost(planned) < 0.7 * lost(simple)
    # The battery is there for the whole event, not only for the first seconds.
    assert planned.battery.min() < -5e4


def test_the_work_ahead_is_what_came_or_what_was_expected() -> None:
    replay = Replay.parse(REPLAY.read_bytes())
    start = replay.common_start + 53 * 3600
    came, expected = (work_ahead(replay, start, 60, known=known) for known in (True, False))
    assert came.shape == expected.shape == (60,)
    assert came.sum() == pytest.approx(expected.sum(), rel=0.3)
    assert (came != expected).any()


def test_the_gateway_plans_where_there_is_more_than_servers() -> None:
    battery = BatterySettings(most_watts=3000, capacity_watt_hours=100)

    async def main(plan: bool) -> bool:
        async with rig(4, battery=battery, battery_key="key", plan_ahead=plan) as r:
            await until(lambda: r.gateway.operator.watts >= 4 * 640)
            await r.operate("POST", "/ebb/event", json={"watts": 2_000, "minutes": 10})
            await until(lambda: r.gateway.operator.phase is Phase.EVENT)
            await asyncio.sleep(1.5)
            _, status = await r.operate("GET", "/ebb/status")
            return bool(status["plans_ahead"])

    assert asyncio.run(main(True))
    assert not asyncio.run(main(False))


SERVERS = "".join(f"[[servers]]\nurl = 'http://10.0.0.{i}:8000'\n" for i in (1, 2))


def test_the_settings_say_whether_to_plan() -> None:
    servers = SERVERS
    assert parse(servers).plan_ahead
    assert not parse(f"plan_ahead = false\n{servers}").plan_ahead
    with pytest.raises(ValueError, match="true or false"):
        parse(f"plan_ahead = 'no'\n{servers}")


def test_the_settings_say_what_users_agreed_to() -> None:
    assert parse(SERVERS).agreed_slowdown == AgreedSlowdown(1, 1, 1)
    told = parse(f"{SERVERS}[agreed_slowdown]\nurgent = 1.1\nstandard = 1.4\nflexible = 4\n")
    assert told.agreed_slowdown == AgreedSlowdown(1.1, 1.4, 4)
    with pytest.raises(ValueError, match="number from 1 to 10"):
        parse(f"{SERVERS}[agreed_slowdown]\nurgent = 0.9\n")
    with pytest.raises(ValueError, match="quick"):
        parse(f"{SERVERS}[agreed_slowdown]\nquick = 2\n")
