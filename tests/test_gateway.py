import asyncio
import contextlib
import http.client
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import openai
import pytest
from ebb._engine import Priority, Settings
from ebb.gateway import app, servers
from ebb.gateway.config import Client, parse
from ebb.gateway.servers import State
from ebb.gateway.stand_in import FakeGpus, StandIn
from gateway_rig import OPERATOR, Rig, free_port, rig, until

HELLO: Any = [{"role": "user", "content": "How do tides work? " * 20}]


async def ask(rig: Rig, tokens: int = 20, key: str = "none", **options: Any) -> Any:
    return await rig.client(key).chat.completions.with_raw_response.create(
        model="any", messages=HELLO, max_tokens=tokens, **options
    )


def holding(per_second: float = 0.0) -> Settings:
    settings = Settings()
    settings.flexible_per_second = per_second
    return settings


def pooled(urgent: int, standard: int, sleeping: int = 0) -> Settings:
    settings = Settings()
    settings.pooled = True
    settings.urgent_servers = urgent
    settings.standard_servers = standard
    settings.sleeping_servers = sleeping
    return settings


def test_the_openai_client_works_unchanged() -> None:
    async def main() -> None:
        async with rig(2) as r:
            client = r.client()
            assert (await client.models.list()).data[0].id == "ebb/stand-in-70b"
            answer = await client.chat.completions.create(
                model="any", messages=HELLO, max_tokens=12
            )
            assert len((answer.choices[0].message.content or "").split()) == 12
            assert answer.usage is not None
            assert answer.usage.completion_tokens == 12
            old = await client.completions.create(model="any", prompt="Tides", max_tokens=3)
            assert old.choices[0].text == "No GPU was "

    asyncio.run(main())


@pytest.mark.parametrize("wants_usage", [False, True])
def test_streams_pass_through_with_usage_only_if_asked_for(wants_usage: bool) -> None:
    async def main() -> None:
        async with rig(2) as r:
            options: Any = {"stream_options": {"include_usage": True}} if wants_usage else {}
            stream = await r.client().chat.completions.create(
                model="any", messages=HELLO, max_tokens=60, stream=True, **options
            )
            chunks = [chunk async for chunk in stream]
            text = "".join(c.choices[0].delta.content or "" for c in chunks if c.choices)
            assert len(text.split()) == 60
            assert len(chunks) > 5
            assert [c.usage.completion_tokens for c in chunks if c.usage] == [60] * wants_usage
            # The gateway knows the length either way.
            total = r.gateway.fleet.totals[Priority.URGENT.value]
            await until(lambda: total.finished == 1)
            assert total.finished_answer_tokens == 60

    asyncio.run(main())


def test_requests_say_how_long_they_can_wait() -> None:
    async def main() -> None:
        async with rig(2, default_priority=Priority.STANDARD) as r:

            async def label(**options: Any) -> str:
                return str((await ask(r, 1, **options)).headers["x-ebb-priority"])

            assert await label() == "standard"
            assert await label(service_tier="flex") == "flexible"
            assert await label(service_tier="priority") == "urgent"
            assert await label(extra_headers={"X-Ebb-Priority": "flexible"}) == "flexible"
            with pytest.raises(openai.BadRequestError, match="not urgent, standard or flexible"):
                await label(extra_headers={"X-Ebb-Priority": "now!"})

    asyncio.run(main())


def test_a_client_cannot_claim_to_be_more_urgent_than_agreed() -> None:
    clients = (
        Client("chat", "chat-key", Priority.URGENT),
        Client("reports", "reports-key", Priority.STANDARD),
    )

    async def main() -> None:
        async with rig(2, clients=clients) as r:

            async def label(key: str, tier: Any = "auto") -> str:
                answer = await ask(r, 1, key, service_tier=tier)
                return str(answer.headers["x-ebb-priority"])

            assert await label("chat-key") == "urgent"
            assert await label("chat-key", "flex") == "flexible"
            assert await label("reports-key") == "standard"
            assert await label("reports-key", "priority") == "standard"
            with pytest.raises(openai.AuthenticationError):
                await label("wrong")

    asyncio.run(main())


def test_only_the_operator_can_start_an_event() -> None:
    async def main() -> None:
        async with rig(2) as r:
            for headers in ({}, {"Authorization": "Bearer wrong"}):
                async with r.http.get(f"{r.url}/ebb/status", headers=headers) as reply:
                    assert reply.status == 401
                body = {"watts": 1000, "minutes": 5}
                async with r.http.post(f"{r.url}/ebb/event", json=body, headers=headers) as reply:
                    assert reply.status == 401
            assert (await r.operate("POST", "/ebb/event", json={"minutes": 5}))[0] == 422
            # A cut needs something to compare with.
            assert (await r.operate("POST", "/ebb/event", json={"cut": 0.2, "minutes": 5}))[
                0
            ] == 409
            assert (await r.operate("DELETE", "/ebb/event"))[0] == 404
            status, body = await r.operate("POST", "/ebb/event", json={"watts": 900, "minutes": 5})
            assert status == 201
            assert body["phase"] == "event"
            assert body["target_watts"] == 900
            assert (await r.operate("DELETE", "/ebb/event"))[0] == 200

    asyncio.run(main())


def test_flexible_requests_wait_and_others_do_not() -> None:
    async def main() -> None:
        async with rig(2) as r:
            fleet = r.gateway.fleet
            fleet.apply(holding())
            flexible = asyncio.create_task(ask(r, service_tier="flex"))
            await until(lambda: fleet.held == 1)
            assert (await ask(r, service_tier="priority")).status_code == 200
            assert not flexible.done()
            fleet.apply(holding(1.0))
            fleet.release(0.5)
            assert fleet.held == 1
            fleet.release(0.5)
            assert (await flexible).status_code == 200
            assert fleet.held == 0

    asyncio.run(main())


@pytest.mark.parametrize("stream", [False, True])
def test_a_held_request_hears_something_while_it_waits(
    stream: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app, "_PATIENCE", 0.05)

    async def main() -> None:
        async with rig(2) as r:
            fleet = r.gateway.fleet
            fleet.apply(holding())
            # This client gives up when it hears nothing for 0.3 seconds.
            client = r.client().with_options(timeout=0.3)
            asking = asyncio.create_task(
                client.chat.completions.create(
                    model="any", messages=HELLO, max_tokens=9, service_tier="flex", stream=stream
                )
            )
            await asyncio.sleep(1)
            assert fleet.held == 1
            fleet.apply(Settings())
            fleet.release(1)
            answer: Any = await asking
            if stream:
                parts = [part.choices[0].delta.content or "" async for part in answer]
                assert len("".join(parts).split()) == 9
            else:
                assert len(answer.choices[0].message.content.split()) == 9
            assert not any(server.jobs for server in fleet.servers)

    asyncio.run(main())


def test_a_held_request_that_fails_in_the_end_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app, "_PATIENCE", 0.05)

    async def main() -> None:
        async with rig(2) as r:
            fleet = r.gateway.fleet
            fleet.apply(holding())
            stream = await r.client().chat.completions.create(
                model="any", messages=HELLO, service_tier="flex", stream=True
            )
            for number in range(2):
                await r.http.post(f"{r.servers}/{number}/break")
            fleet.apply(Settings())
            fleet.release(1)
            with pytest.raises(openai.APIError, match=r"failed to answer|No AI server"):
                async for _ in stream:
                    pass

    monkeypatch.setattr(servers, "_GIVE_UP", 0.5)
    asyncio.run(main())


@pytest.mark.parametrize("patience", [0.05, 10])
def test_a_client_that_hangs_up_leaves_the_line(
    patience: float, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app, "_PATIENCE", patience)

    async def main() -> None:
        async with rig(2) as r:
            fleet = r.gateway.fleet
            fleet.apply(holding())
            waiting = asyncio.create_task(ask(r, service_tier="flex"))
            await until(lambda: fleet.held == 1)
            await asyncio.sleep(0.1)
            waiting.cancel()
            await until(lambda: fleet.held == 0)

    asyncio.run(main())


def test_work_is_shared_out_within_its_pool() -> None:
    async def main() -> None:
        async with rig(4) as r:
            fleet = r.gateway.fleet
            fleet.apply(pooled(urgent=2, standard=1))
            asks = [ask(r, 300, service_tier="priority") for _ in range(6)]
            asks += [ask(r, 300, service_tier="default") for _ in range(2)]
            running = asyncio.gather(*asks)
            await until(lambda: sum(len(s.jobs) for s in fleet.servers) == 8)
            assert [len(s.jobs) for s in fleet.servers] == [3, 3, 0, 2]
            await running

    asyncio.run(main())


def test_a_server_finishes_its_work_before_it_sleeps_and_wakes_again() -> None:
    async def main() -> None:
        async with rig(3, speed=4) as r:
            fleet = r.gateway.fleet
            running = asyncio.gather(*(ask(r, 400) for _ in range(3)))
            await until(lambda: all(len(s.jobs) == 1 for s in fleet.servers))
            fleet.apply(pooled(urgent=1, standard=1, sleeping=1))
            await asyncio.sleep(0.2)
            assert fleet.servers[1].state is State.AWAKE
            assert all(answer.status_code == 200 for answer in await running)
            await until(lambda: fleet.servers[1].state is State.ASLEEP)
            assert fleet.asleep == 1
            fleet.apply(Settings())
            await until(lambda: fleet.servers[1].state is State.AWAKE)

    asyncio.run(main())


def test_a_server_that_dies_costs_its_clients_time_but_no_answer() -> None:
    async def main() -> None:
        async with rig(3) as r:
            fleet = r.gateway.fleet
            running = asyncio.gather(*(ask(r, 200) for _ in range(6)))
            await until(lambda: all(len(s.jobs) == 2 for s in fleet.servers))
            await r.http.post(f"{r.servers}/0/break")
            assert [answer.status_code for answer in await running] == [200] * 6
            await until(lambda: fleet.servers[0].state is State.BROKEN)
            assert len(fleet.working) == 2
            await r.http.post(f"{r.servers}/0/repair")
            await until(lambda: fleet.servers[0].state is State.AWAKE)

    asyncio.run(main())


def test_prometheus_can_read_the_state() -> None:
    async def main() -> None:
        async with rig(2) as r:
            await ask(r, 10, service_tier="flex")
            await until(lambda: r.gateway.operator.watts > 0)
            async with r.http.get(f"{r.url}/metrics") as reply:
                page = await reply.text()
            assert 'ebb_requests_total{priority="flexible",status="200"} 1.0' in page
            assert 'ebb_servers{state="awake"} 2.0' in page
            assert "ebb_power_watts" in page

    asyncio.run(main())


def test_the_configuration_names_variables_and_never_holds_keys() -> None:
    text = """
        default_priority = "standard"
        operator_key_env = "OPERATOR"
        [[servers]]
        url = "http://a:8000/"
        agent = "http://a:9101"
        [[servers]]
        url = "http://b:8000"
        [[clients]]
        name = "reports"
        key_env = "REPORTS"
        priority = "flexible"
    """
    config = parse(text, {"OPERATOR": OPERATOR, "REPORTS": "secret"})
    assert config.servers[0].url == "http://a:8000"
    assert config.servers[1].agent is None
    assert config.default_priority is Priority.STANDARD
    assert config.clients == (Client("reports", "secret", Priority.FLEXIBLE),)
    with pytest.raises(ValueError, match="REPORTS is not set"):
        parse(text, {"OPERATOR": OPERATOR})
    with pytest.raises(ValueError, match="unknown setting 'colour'"):
        parse('colour = "blue"\n' + text, {})
    with pytest.raises(ValueError, match="at least two servers"):
        parse('[[servers]]\nurl = "http://a"', {})


def test_an_idle_connection_stays_open() -> None:
    port = free_port()
    options = ("--stand-ins", "http://127.0.0.1:1", "--port", str(port))
    process = subprocess.Popen([sys.executable, "-m", "ebb.cli", "gateway", *options])
    try:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        for _ in range(100):
            with contextlib.suppress(ConnectionRefusedError):
                connection.connect()
                break
            time.sleep(0.1)
        for pause in (6, 0):
            connection.request("GET", "/metrics")
            assert connection.getresponse().read()
            assert connection.sock is not None
            time.sleep(pause)
    finally:
        process.terminate()
        process.wait()


def test_two_servers_on_one_machine_add_to_the_same_counters(tmp_path: Path) -> None:
    old, new = StandIn(), StandIn()
    both = [FakeGpus(old, tmp_path), FakeGpus(new, tmp_path)]
    last = 0
    for _ in range(20):
        for stand_in, gpus in zip((old, new), both, strict=True):
            time.sleep(0.005)
            stand_in.advance()
            gpus.advance()
            shown = int((tmp_path / "gpu3.energy").read_text())
            assert shown >= last
            last = shown
    assert 4 * last / 1e3 == pytest.approx(old.joules + new.joules, rel=1e-4)
