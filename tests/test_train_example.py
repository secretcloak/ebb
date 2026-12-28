"""Trains a real model with PyTorch, and takes its power away in the middle."""

import asyncio
import importlib.util
import os
import re
import sys
from pathlib import Path

import pytest
from ebb.gateway.config import TrainingConfig
from gateway_rig import Rig, rig, until

SCRIPT = Path(__file__).parents[1] / "examples/train.py"
# PyTorch may live in an environment of its own.
PYTHON = os.environ.get("EBB_TORCH_PYTHON", sys.executable)
STEPS = 150

pytestmark = pytest.mark.skipif(
    "EBB_TORCH_PYTHON" not in os.environ and importlib.util.find_spec("torch") is None,
    reason="PyTorch is not installed",
)


async def train(ebb: str, checkpoint: Path) -> asyncio.subprocess.Process:
    options = ("--ebb", ebb, "--checkpoint", str(checkpoint), "--steps", str(STEPS))
    return await asyncio.create_subprocess_exec(
        PYTHON, str(SCRIPT), *options, "--save-every", "40", stdout=asyncio.subprocess.PIPE
    )


async def result(process: asyncio.subprocess.Process) -> tuple[str, str]:
    """All that it printed, and the fingerprint of the weights."""
    printed, _ = await asyncio.wait_for(process.communicate(), 120)
    text = printed.decode()
    assert process.returncode == 0, text
    found = re.search(r"weights ([0-9a-f]{64})", text)
    assert found is not None, text
    return text, found[1]


async def interrupted(r: Rig, checkpoint: Path) -> tuple[str, str]:
    job = r.gateway.fleet.training.all[0]
    first = await train(r.url, checkpoint)
    await until(lambda: job.steps > 25, 60)
    await r.operate("POST", "/ebb/event", json={"watts": 3_500, "minutes": 10})
    await until(lambda: job.state == "paused", 30)
    paused_at = job.steps
    assert job.saved_steps == paused_at
    await asyncio.sleep(1)
    assert job.steps == paused_at
    first.kill()  # The machine is lost while the job waits.
    await first.wait()
    second = await train(r.url, checkpoint)
    await until(lambda: job.state == "paused" and job.steps > paused_at, 60)
    await r.operate("DELETE", "/ebb/event")
    printed, weights = await result(second)
    assert f"going on after step {paused_at}\n" in printed
    return printed, weights


WORKER = """
import os, sys, time
import torch.distributed as group
from ebb.training import GridFriendly

rank = int(os.environ["RANK"])
group.init_process_group("gloo", "file://" + sys.argv[1], rank=rank, world_size=2)
grid = GridFriendly("writer", lambda: print("saved", grid.steps, flush=True), url=sys.argv[2])
while grid.saved_steps == 0:
    time.sleep(0.01 * (1 + rank))  # One of them is slower.
    grid.after_step()
print("done", grid.steps, flush=True)
"""


def test_all_processes_of_a_distributed_job_stop_after_the_same_step(tmp_path: Path) -> None:
    async def main() -> None:
        job = TrainingConfig("writer", machines=1, step_seconds=0.1)
        async with rig(4, training=(job,)) as r:
            workers = [
                await asyncio.create_subprocess_exec(
                    PYTHON,
                    *("-c", WORKER, str(tmp_path / "meet"), r.url),
                    env={**os.environ, "RANK": str(rank)},
                    stdout=asyncio.subprocess.PIPE,
                )
                for rank in range(2)
            ]
            live = r.gateway.fleet.training.all[0]
            await until(lambda: live.steps > 5, 60)
            await r.operate("POST", "/ebb/event", json={"watts": 3_500, "minutes": 10})
            await until(lambda: live.state == "paused", 30)
            await r.operate("DELETE", "/ebb/event")
            first, second = [await asyncio.wait_for(w.communicate(), 30) for w in workers]
            step = live.saved_steps
            assert first == second == (f"saved {step}\ndone {step}\n".encode(), None)

    asyncio.run(main())


def test_an_interrupted_job_ends_with_the_same_weights_bit_for_bit(tmp_path: Path) -> None:
    async def main() -> None:
        job = TrainingConfig("writer", machines=1, step_seconds=0.1)
        async with rig(4, training=(job,)) as r:
            calm = await train("http://127.0.0.1:9", tmp_path / "calm.pt")  # Without Ebb.
            (_, expected), (_, found) = await asyncio.gather(
                result(calm), interrupted(r, tmp_path / "interrupted.pt")
            )
        assert found == expected

    asyncio.run(main())
