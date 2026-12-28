"""The limit of the grid counts for cooling and power losses too."""

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from ebb._engine import Building, BuildingConfig, Replay, SiteConfig
from ebb.events import run_event
from ebb.gateway.building import LiveBuilding
from ebb.gateway.config import BuildingSettings, parse
from gateway_rig import Rig, rig, until

REPLAY = Path(__file__).parents[1] / "data/replays/azure-2024.ebbr"
KEY = "building-key"
SETTINGS = BuildingSettings(rated_watts=4 * 2830, unload_seconds=10, most_warmer_kelvin=4)


def test_a_whole_site_keeps_a_promise_that_the_machines_alone_would_break() -> None:
    replay = Replay.parse(REPLAY.read_bytes())
    start = replay.common_start + 62 * 3600 + 1800
    building = BuildingConfig()
    aware = run_event(replay, start, 0.2, 30, 0, building=building)
    assert aware.kept
    assert aware.baseline > 1.25 * aware.machines[0]
    forgetful = run_event(replay, start, 0.2, 30, 0, building=building, believed=SiteConfig())
    assert not forgetful.kept


def test_an_estimate_follows_the_machines_as_late_as_real_cooling() -> None:
    live = LiveBuilding(SETTINGS)
    live.measure(1, 0)  # Before the first reading.
    live.measure(1, 8000)
    steady = Building.steady(live.simulated(), 8000)
    assert live.power.total == pytest.approx(steady.total)
    for _ in range(50):
        live.measure(1, 4000)
    assert live.power.cooling == pytest.approx(steady.cooling)
    for _ in range(3600):
        live.measure(1, 4000)
    assert live.power.total == pytest.approx(
        Building.steady(live.simulated(), 4000).total, rel=0.01
    )
    live.allow_warmer(4)  # Nobody is there to do it.
    assert live.warmer_kelvin == 0


class Management:
    """A building management system with a simulated building."""

    def __init__(self, r: Rig) -> None:
        self._rig = r
        self.building = Building(LiveBuilding(SETTINGS).simulated())
        self.statuses: set[int] = set()

    async def run(self) -> None:
        last = time.monotonic()
        while True:
            await asyncio.sleep(0.1)
            now = time.monotonic()
            found = self._rig.gateway.operator
            assert self._rig.gateway.fleet.building is not None
            machines = found.watts - self._rig.gateway.fleet.building.power.total
            power = self.building.advance(round(now - last, 1), max(machines, 1))
            last = now
            report = {"cooling_watts": power.cooling, "losses_watts": power.losses}
            headers = {"Authorization": f"Bearer {KEY}"}
            url = f"{self._rig.url}/ebb/building"
            async with self._rig.http.post(url, json=report, headers=headers) as reply:
                self.statuses.add(reply.status)
                self.building.allow_warmer((await reply.json())["warmer_kelvin"])


@contextlib.asynccontextmanager
async def site() -> AsyncIterator[tuple[Rig, Management]]:
    async with rig(4, building=SETTINGS, building_key=KEY) as r:
        # Four idle servers draw 640 W each.
        await until(lambda: r.gateway.operator.watts > 4 * 640)
        management = Management(r)
        task = asyncio.create_task(management.run())
        try:
            yield r, management
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


def test_the_building_reports_and_is_told_to_let_the_water_get_warmer() -> None:
    async def main() -> None:
        async with site() as (r, management):
            live = r.gateway.fleet.building
            assert live is not None
            await until(lambda: live.metered)
            steady = Building.steady(live.simulated(), 4 * 640).total
            await until(lambda: r.gateway.operator.watts == pytest.approx(2560 + steady, rel=0.02))
            await r.operate("POST", "/ebb/event", json={"watts": 3_300, "minutes": 10})
            await until(lambda: 0 < management.building.allowed_warmer <= 4)
            await until(lambda: r.gateway.operator.watts < 3_300)
            _, status = await r.operate("GET", "/ebb/status")
            assert status["building"]["metered"] is True
            assert 0 < status["building"]["warmer_kelvin"] <= 4
            async with r.http.get(f"{r.url}/metrics") as reply:
                assert "ebb_cooling_warmer_kelvin 0.0" not in await reply.text()
            assert management.statuses == {200}

    asyncio.run(main())


def test_a_stranger_cannot_report_for_the_building() -> None:
    async def main() -> None:
        report = {"cooling_watts": 1}
        async with rig(4, building=SETTINGS, building_key=KEY) as r:
            assert (await r.operate("POST", "/ebb/building", json=report))[0] == 401
        async with rig(4) as r:
            assert (await r.operate("POST", "/ebb/building", json=report))[0] == 404

    asyncio.run(main())


def test_the_settings_name_the_building() -> None:
    servers = "".join(f"[[servers]]\nurl = 'http://10.0.0.{i}:8000'\n" for i in (1, 2))
    text = f"building_key_env = 'KEY'\n{servers}[building]\nrated_watts = 5000\nheat_per_watt = 4\n"
    config = parse(text, {"KEY": KEY})
    assert config.building_key == KEY
    assert config.building is not None
    assert config.building.numbers() == {
        "rated_watts": 5000,
        "heat_per_watt": 4,
        "most_warmer_kelvin": 0,
    }
    with pytest.raises(ValueError, match="colour"):
        parse(text + "colour = 1\n", {"KEY": KEY})
