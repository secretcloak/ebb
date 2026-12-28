"""Several copies of the gateway, each a real process that can be killed or frozen."""

import asyncio
import signal
import time
from pathlib import Path
from typing import Any

from site_rig import Copy, eventually, site, works

HELLO: Any = [{"role": "user", "content": "How do tides work? " * 20}]


async def knows(copy: Copy, leader: Copy) -> bool:
    """Whether the copy has heard from the one that steers, and can pass questions on to it."""
    status, body = await copy.operate("GET", "/ebb/status")
    return status == 200 and body["copies"]["leader"] == leader.name


async def ask(copy: Copy, tokens: int = 5, tier: Any = "priority") -> Any:
    return await copy.client().chat.completions.create(
        model="any", messages=HELLO, max_tokens=tokens, service_tier=tier
    )


def test_all_copies_answer_and_one_steers(tmp_path: Path) -> None:
    async def main() -> None:
        async with site(tmp_path, copies=3, servers=4) as s:
            leader = await s.next_leader()
            others = [copy for copy in s.copies.values() if copy is not leader]
            for copy in others:
                await eventually(lambda copy=copy: knows(copy, leader))
            for copy in s.copies.values():
                assert (await ask(copy)).usage.completion_tokens == 5
                # Every copy can say how things are, whichever is asked.
                status, body = await copy.operate("GET", "/ebb/status")
                assert status == 200
                assert body["copies"]["leader"] == leader.name
                assert body["copies"]["leads"]
                assert len(body["copies"]["others"]) == 2
            # An event that is started at one copy holds flexible requests at all of them.
            status, body = await others[0].operate(
                "POST", "/ebb/event", json={"watts": 2100, "minutes": 5}
            )
            assert status == 201, body
            await asyncio.sleep(1.5)  # The controller looks once a second.
            held = [asyncio.create_task(ask(copy, tier="flex")) for copy in others for _ in "123"]
            for copy in s.copies.values():
                await eventually(lambda copy=copy: is_at(copy, "ebb_event_active", 1))
                await eventually(lambda copy=copy: is_at(copy, "ebb_held_requests", 6))
                assert (await ask(copy)).usage.completion_tokens == 5
            assert not any(task.done() for task in held)
            assert (await others[1].operate("DELETE", "/ebb/event"))[0] == 200
            assert len(await asyncio.gather(*held)) == 6

    asyncio.run(main())


async def is_at(copy: Copy, name: str, value: float) -> bool:
    return await copy.metric(name) == value


def test_a_killed_leader_is_replaced_during_an_event(tmp_path: Path) -> None:
    async def main() -> None:
        async with site(tmp_path, copies=3, servers=4) as s:
            leader = await s.next_leader()
            await asyncio.sleep(3)
            await leader.operate("POST", "/ebb/event", json={"watts": 2100, "minutes": 5})
            others = [copy for copy in s.copies.values() if copy is not leader]
            await asyncio.sleep(1.5)
            held = [asyncio.create_task(ask(copy, tier="flex")) for copy in others]
            long = [asyncio.create_task(ask(copy, tokens=300)) for copy in others]
            await asyncio.sleep(0.5)
            s.kill(leader)
            died = time.monotonic()
            successor = await s.next_leader()
            assert time.monotonic() - died < 5
            # Nobody at the other copies has noticed anything.
            for answer in await asyncio.gather(*long):
                assert answer.usage.completion_tokens == 300
            status, body = await successor.operate("GET", "/ebb/status")
            assert status == 200
            assert body["phase"] == "event"
            assert body["target_watts"] == 2100
            assert 285 < body["seconds_left"] < 300
            assert not any(task.done() for task in held)
            await others[0].operate("DELETE", "/ebb/event")
            await asyncio.gather(*held)

    asyncio.run(main())


def test_a_frozen_leader_does_no_harm_when_it_wakes_up(tmp_path: Path) -> None:
    async def main() -> None:
        async with site(tmp_path, copies=2, servers=3) as s:
            leader = await s.next_leader()
            assert leader.process is not None
            leader.process.send_signal(signal.SIGSTOP)
            successor = await s.next_leader(besides=leader)
            term = s.api.lease["spec"]["leaseTransitions"]
            leader.process.send_signal(signal.SIGCONT)
            await asyncio.sleep(2)
            assert await s.leader() is successor
            assert s.api.lease["spec"]["leaseTransitions"] == term
            status, body = await leader.operate("GET", "/ebb/status")
            assert status == 200
            assert body["copies"]["leader"] == successor.name

    asyncio.run(main())


def test_a_new_copy_takes_no_requests_before_it_knows_the_rules(tmp_path: Path) -> None:
    async def main() -> None:
        async with site(tmp_path, copies=2, servers=2) as s:
            leader = await s.next_leader()
            assert leader.process is not None
            leader.process.send_signal(signal.SIGSTOP)
            new = s.start(3)
            await eventually(lambda: works(new, 2))
            # It has found the servers, but it cannot know which of them are about to sleep.
            assert not await new.is_ready()
            other = await s.next_leader(besides=leader)
            await eventually(lambda: new.is_ready())
            assert await knows(new, other) or await new.leads()

    asyncio.run(main())


def test_steering_goes_on_without_kubernetes(tmp_path: Path) -> None:
    async def main() -> None:
        async with site(tmp_path, copies=2, servers=5) as s:
            leader = await s.next_leader()
            s.api.down = True
            await asyncio.sleep(5)
            assert await s.leader() is leader
            await leader.operate("POST", "/ebb/event", json={"watts": 2500, "minutes": 60})
            await eventually(lambda: some_sleep(leader))
            s.api.down = False
            await asyncio.sleep(2)
            assert await s.leader() is leader
            assert s.api.lease["spec"]["holderIdentity"] == leader.name

    asyncio.run(main())


async def some_sleep(copy: Copy) -> bool:
    return await copy.metric('ebb_servers{state="asleep"}') > 0


def test_a_leader_that_stops_hands_over_at_once(tmp_path: Path) -> None:
    async def main() -> None:
        async with site(tmp_path, copies=2, servers=3) as s:
            leader = await s.next_leader()
            busy = asyncio.create_task(ask(leader, tokens=150))
            await asyncio.sleep(0.5)
            s.api.begin_to_delete(leader.name)
            assert leader.process is not None
            leader.process.terminate()
            left = time.monotonic()
            successor = await s.next_leader(besides=leader)
            assert time.monotonic() - left < 2
            assert (await ask(successor)).usage.completion_tokens == 5
            assert (await busy).usage.completion_tokens == 150  # It finishes what it has begun.

    asyncio.run(main())
