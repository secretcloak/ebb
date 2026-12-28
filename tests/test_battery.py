"""A battery covers what is above the limit until the machines are there."""

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator
from pathlib import Path

import numpy as np
import pytest
from ebb._engine import Battery, BatteryConfig, BatteryOrder, Replay
from ebb.events import run_event
from ebb.gateway.battery import LiveBattery
from ebb.gateway.config import BatterySettings, parse
from gateway_rig import Rig, rig, until

REPLAY = Path(__file__).parents[1] / "data/replays/azure-2024.ebbr"
KEY = "battery-key"
SETTINGS = BatterySettings(most_watts=3000, capacity_watt_hours=100)


def test_a_cut_is_there_within_two_seconds() -> None:
    replay = Replay.parse(REPLAY.read_bytes())
    start = replay.common_start + 62 * 3600 + 1800
    without = run_event(replay, start, 0.2, 10, 0)
    assert without.reached_after is not None and without.reached_after > 2
    battery = BatteryConfig(1.5e5, 1.5e5 * 900)
    result = run_event(replay, start, 0.2, 10, 0, battery=battery)
    assert result.kept
    assert np.all(result.power[2:] <= result.target)
    # The machines go down as well, so it soon has nothing left to do.
    assert result.battery[:30].min() < -1e4
    assert result.battery[300:].min() > -5e4


class Controls:
    """The controls of a simulated battery, which follow the meter of the whole site."""

    def __init__(self, r: Rig) -> None:
        self._rig = r
        assert r.gateway.fleet.battery is not None
        self.battery = Battery(r.gateway.fleet.battery.simulated())
        self.statuses: set[int] = set()

    async def run(self) -> None:
        last = time.monotonic()
        while True:
            await asyncio.sleep(0.05)
            now = time.monotonic()
            live = self._rig.gateway.fleet.battery
            assert live is not None
            others = self._rig.gateway.operator.watts - live.watts
            watts = self.battery.advance(now - last, others)
            last = now
            report = {
                "watts": watts,
                "left_watt_hours": self.battery.left_joules / 3600,
                "full": self.battery.full,
            }
            headers = {"Authorization": f"Bearer {KEY}"}
            url = f"{self._rig.url}/ebb/battery"
            async with self._rig.http.post(url, json=report, headers=headers) as reply:
                self.statuses.add(reply.status)
                orders = await reply.json()
            cover = orders["cover_above_watts"]
            self.battery.obey(
                BatteryOrder(float("inf") if cover is None else cover, orders["charge_below_watts"])
            )


@contextlib.asynccontextmanager
async def site() -> AsyncIterator[tuple[Rig, Controls]]:
    async with rig(4, battery=SETTINGS, battery_key=KEY) as r:
        # Four idle servers draw 640 W each.
        await until(lambda: r.gateway.operator.watts >= 4 * 640)
        controls = Controls(r)
        task = asyncio.create_task(controls.run())
        try:
            yield r, controls
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


def test_the_battery_reports_and_is_told_when_to_help() -> None:
    async def main() -> None:
        async with site() as (r, controls):
            live = r.gateway.fleet.battery
            assert live is not None
            await until(lambda: live.reports)
            assert live.orders() == {"cover_above_watts": None, "charge_below_watts": 0}
            left = controls.battery.left_joules
            # Less than what the last awake server needs, so only the battery can do it.
            await r.operate("POST", "/ebb/event", json={"watts": 500, "minutes": 10})
            await until(lambda: live.watts < 0)
            await until(lambda: r.gateway.operator.watts <= 500, 5)
            assert controls.battery.left_joules < left
            _, status = await r.operate("GET", "/ebb/status")
            assert status["battery"]["reports"] is True
            assert status["battery"]["cover_above_watts"] == pytest.approx(499)
            async with r.http.get(f"{r.url}/metrics") as reply:
                assert "ebb_battery_watts -" in await reply.text()
            assert controls.statuses == {200}

    asyncio.run(main())


def test_a_copy_that_takes_over_knows_the_battery() -> None:
    first, second = LiveBattery(SETTINGS), LiveBattery(SETTINGS)
    assert first.memory() is None
    second.recall(None)
    assert second.watts == 0
    first.hear(-300, 60, False)
    first.order = BatteryOrder(900, 700)
    second.recall(first.memory())
    assert second.watts == -300
    assert second.orders() == {"cover_above_watts": 900, "charge_below_watts": 700}


def test_a_stranger_cannot_report_for_the_battery() -> None:
    async def main() -> None:
        report = {"watts": 1, "left_watt_hours": 1, "full": True}
        async with rig(4, battery=SETTINGS, battery_key=KEY) as r:
            assert (await r.operate("POST", "/ebb/battery", json=report))[0] == 401
        async with rig(4) as r:
            assert (await r.operate("POST", "/ebb/battery", json=report))[0] == 404

    asyncio.run(main())


def test_the_settings_name_the_battery() -> None:
    servers = "".join(f"[[servers]]\nurl = 'http://10.0.0.{i}:8000'\n" for i in (1, 2))
    text = f"battery_key_env = 'KEY'\n{servers}[battery]\nmost_watts = 5000\n"
    config = parse(text + "capacity_watt_hours = 2000\nown_watts = 50\n", {"KEY": KEY})
    assert config.battery_key == KEY
    assert config.battery is not None
    simulated = LiveBattery(config.battery).simulated()
    assert (simulated.capacity_joules, simulated.own_share) == (7.2e6, 0.01)
    with pytest.raises(ValueError, match="some energy"):
        parse(text + "capacity_watt_hours = 0\n", {"KEY": KEY})
