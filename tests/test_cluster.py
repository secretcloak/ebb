"""The gateway in Kubernetes: servers and machines come, go and fail."""

import asyncio
from pathlib import Path

import aiohttp
import pytest
from cluster_rig import world
from ebb._engine import Settings, TrainingOrder
from ebb.gateway.config import TrainingConfig, parse
from ebb.gateway.servers import State
from gateway_rig import Rig, until


def test_servers_are_found_and_measured(tmp_path: Path) -> None:
    async def main() -> None:
        async with world(tmp_path, 3) as w:
            # Three idle servers draw 640 W each.
            await until(lambda: w.gateway.operator.watts == pytest.approx(1920, rel=0.01))
            slow = Settings()
            slow.pooled = True
            slow.urgent_servers = 1
            slow.standard_servers = 2
            slow.standard_clock = 0.6
            w.gateway.fleet.apply(slow)
            await until(
                lambda: sorted(round(s.clock, 2) for s in w.machines.values()) == [0.6, 0.6, 1]
            )

    asyncio.run(main())


def test_a_server_that_leaves_finishes_its_work(tmp_path: Path) -> None:
    async def main() -> None:
        async with world(tmp_path, 2) as w, aiohttp.ClientSession() as http:
            client = Rig(w.gateway, w.url, "", http).client()
            stream = await client.chat.completions.create(
                model="any",
                messages=[{"role": "user", "content": "Hello"}],
                max_tokens=100,
                stream=True,
            )
            await anext(stream)
            busy = next(s for s in w.gateway.fleet.servers if s.jobs)
            number = busy.url.split(":")[1].rsplit(".", 1)[1]
            w.api.begin_to_delete(f"vllm-{number}")
            await until(lambda: busy.state is State.LEAVING)
            assert w.working == 1
            assert busy in w.gateway.fleet.servers  # Its power still counts.
            assert [chunk async for chunk in stream][-1].choices[0].finish_reason == "length"
            w.api.delete(f"vllm-{number}")
            await until(lambda: busy not in w.gateway.fleet.servers)
            # The machine is still on, and still measured.
            await until(lambda: w.gateway.operator.watts == pytest.approx(1280, rel=0.01))

    asyncio.run(main())


def test_new_servers_join_and_failures_of_kubernetes_change_nothing(tmp_path: Path) -> None:
    async def main() -> None:
        async with world(tmp_path, 2) as w:
            w.api.token = "second"  # Kubernetes replaced the token, and the list has to be new.
            w.api.forget()
            await asyncio.sleep(0.5)
            assert w.working == 2
            await w.start(3)
            (tmp_path / "token").write_text("second\n")
            await until(lambda: w.working == 3)
            assert w.api.lists > 2

    asyncio.run(main())


def test_a_server_works_without_an_agent(tmp_path: Path) -> None:
    async def main() -> None:
        async with world(tmp_path, 2) as w:
            await w.start(3, agent=False)
            await until(lambda: w.working == 3)
            await until(lambda: w.gateway.operator.watts == pytest.approx(1920, rel=0.01))
            assert w.metered == 2
            w.api.delete("agent-1")
            await until(lambda: w.metered == 1)
            assert w.working == 3

    asyncio.run(main())


def test_a_meter_that_is_stuck_is_not_believed(tmp_path: Path) -> None:
    async def main() -> None:
        async with world(tmp_path, 2) as w:
            await until(lambda: w.gateway.operator.watts == pytest.approx(1280, rel=0.01))
            w.agents["vllm-1"].state.meter = "stuck"
            await until(lambda: w.metered == 1)
            await asyncio.sleep(1.5)
            # Its machine has not stopped using power, only its counter has stopped moving.
            assert w.gateway.operator.watts == pytest.approx(1280, rel=0.01)
            w.agents["vllm-1"].state.meter = "works"
            seen = []

            def back() -> bool:
                seen.append(w.gateway.operator.watts)
                return w.metered == 2

            await until(back)
            assert max(seen) < 1300

    asyncio.run(main())


def test_two_servers_on_one_machine_are_counted_once(tmp_path: Path) -> None:
    async def main() -> None:
        async with world(tmp_path, 2) as w:
            pod = w.api.pods["vllm-2"]
            w.api.delete("vllm-2")
            await until(lambda: w.working == 1)
            pod["metadata"]["uid"] = "another"
            pod["spec"]["nodeName"] = "node-1"
            w.api.pods["vllm-2"] = pod
            w.api._tell("ADDED", pod)
            await until(lambda: w.working == 2)
            agent = w.gateway.fleet.servers[0].agent
            assert agent is not None
            assert len(agent.servers) == 2
            # Two machines with 640 W each, whoever lives on them.
            await until(lambda: w.gateway.operator.watts == pytest.approx(1280, rel=0.01))
            slow = Settings()
            slow.pooled = True
            slow.urgent_servers = slow.standard_servers = 1
            slow.standard_clock = 0.6
            w.gateway.fleet.apply(slow)
            await asyncio.sleep(0.5)
            # The urgent server needs its speed, so the machine stays fast.
            assert w.machines["vllm-1"].clock == 1

    asyncio.run(main())


def test_the_machines_of_a_training_job_are_found(tmp_path: Path) -> None:
    async def main() -> None:
        config = TrainingConfig("writer", machines=2, pods="job=writer")
        async with world(tmp_path, 2, training=(config,)) as w:
            job = w.gateway.fleet.training.all[0]
            await w.start_agent(3)
            w.api.run("writer-0", "job=writer", "10.0.0.3", "node-3")
            await until(lambda: len(job.agents) == 1)
            assert not job.metered  # The other half of the job is missing.
            await w.start_agent(4)
            w.api.run("writer-1", "job=writer", "10.0.0.4", "node-4")
            await until(lambda: job.metered)
            assert job.watts == pytest.approx(2 * 640, rel=0.01)
            assert w.working == 2

            await w.gateway.fleet.training.apply([TrainingOrder(500, False)], 0)
            limits = {name: agent.state.limit for name, agent in w.agents.items()}
            assert limits == {"vllm-1": 0, "vllm-2": 0, "agent-3": 500, "agent-4": 500}
            w.api.delete("writer-1")
            await until(lambda: len(job.agents) == 1)

    asyncio.run(main())


def test_the_configuration_needs_a_cluster() -> None:
    with pytest.raises(ValueError, match="inside a cluster"):
        parse('[kubernetes]\nservers = "app=vllm"\n', {})
    with pytest.raises(ValueError, match="unknown setting"):
        parse('[kubernetes]\nserver = "app=vllm"\n', {})
