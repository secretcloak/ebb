"""A whole grid event over HTTP with recorded traffic, eight times faster than real time."""

import asyncio
from pathlib import Path

from ebb._engine import Phase, Replay
from ebb.gateway.traffic import play
from gateway_rig import rig, until

REPLAY = Path(__file__).parent.parent / "data/replays/azure-2024.ebbr"
SPEED = 8
SERVERS = 6


def test_live_servers_make_a_cut_hold_it_and_answer_everyone() -> None:
    async def main() -> None:
        replay = Replay.parse(REPLAY.read_bytes())
        async with rig(SERVERS, speed=SPEED) as r:
            operator = r.gateway.operator
            finished = False
            traffic = asyncio.create_task(
                play(
                    r.url,
                    replay,
                    replay.common_start + 14 * 3600,
                    SERVERS / 25,
                    3600,
                    speed=SPEED,
                    until=lambda: finished,
                )
            )
            await asyncio.sleep(90 / SPEED)
            usual = operator.usual_watts
            status, body = await r.operate("POST", "/ebb/event", json={"cut": 0.15, "minutes": 3})
            assert status == 201
            target = body["target_watts"]
            assert 0.8 * usual < target < 0.9 * usual

            watts = []
            most_held = 0
            while operator.phase is Phase.EVENT:
                await asyncio.sleep(1 / SPEED)
                watts.append(operator.watts)
                most_held = max(most_held, r.gateway.fleet.held)
            assert len(watts) > 120
            assert min(watts[:60]) <= target
            steady = watts[60:]
            assert sum(steady) / len(steady) <= target
            assert most_held > 20

            # New requests stop, and those that were held are answered one after the other.
            finished = True
            answers = await traffic
            assert r.gateway.fleet.held == 0
            await until(lambda: operator.phase is Phase.NORMAL)
            assert {answer.status for answer in answers} == {200}

    asyncio.run(main())
