import asyncio
import contextlib
import threading
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest
from ebb import training
from ebb._engine import TrainingHardware
from ebb.gateway.config import TrainingConfig, parse
from ebb.training import GridFriendly, write_safely
from fastapi import FastAPI, HTTPException, Request
from gateway_rig import Rig, rig, serving, until

KEY = "training-key"


class Trainer:
    """A training job on two machines, whose steps take no work."""

    def __init__(self, step_seconds: float = 0.05) -> None:
        self.saves: list[int] = []
        self.steps_when_saved = 0
        self.link: GridFriendly | None = None
        self.app = FastAPI()
        self.cap = 0.0  # What the gateway allows each GPU, or 0.
        self._term = 0
        self._joules = 0.0
        self._last = time.monotonic()
        self._step_seconds = step_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.app.get("/power")(self._power)
        self.app.post("/clock")(self._clock)

    # The agent on its machines.

    @property
    def watts(self) -> float:
        machine = TrainingHardware()
        busy = self.link is not None and self.link.state == "training"
        return machine.watts(self.cap or 700) if busy else machine.holding_watts

    async def _power(self) -> dict[str, float]:
        now = time.monotonic()
        self._joules += self.watts * (now - self._last)
        self._last = now
        return {"seconds": now, "joules": self._joules, "clock": 1, "limit": self.cap}

    async def _clock(self, request: Request) -> None:
        order = await request.json()
        if order["term"] < self._term:
            raise HTTPException(409)
        self._term = order["term"]
        self.cap = order["watts"]

    # The job itself.

    def _train(self, link: GridFriendly) -> None:
        while not self._stop.is_set():
            time.sleep(self._step_seconds)
            link.after_step()

    def start(self, url: str, key: str | None = KEY) -> None:
        self.link = link = GridFriendly("llama", self._save, url=url, key=key)
        self._thread = threading.Thread(target=self._train, args=(link,), daemon=True)
        self._thread.start()

    def _save(self) -> None:
        assert self.link is not None
        self.saves.append(self.link.steps)

    def stop(self) -> None:
        self._stop.set()
        if self.link is not None:
            self.link.close()


@contextlib.asynccontextmanager
async def site(agent: bool = True) -> AsyncIterator[tuple[Rig, Trainer]]:
    trainer = Trainer()
    async with serving(trainer.app) as address:
        agents = (address,) if agent else ()
        job = TrainingConfig("llama", machines=1, agents=agents, step_seconds=0.05)
        async with rig(4, training=(job,), training_key=KEY) as r:
            trainer.start(r.url)
            try:
                await until(lambda: r.gateway.fleet.training.all[0].listens)
                await until(lambda: r.gateway.operator.watts > 7920)
                yield r, trainer
            finally:
                trainer.stop()


async def status(r: Rig) -> dict[str, Any]:
    _, found = await r.operate("GET", "/ebb/status")
    job: dict[str, Any] = found["training"][0]
    return job


def test_a_job_slows_down_and_then_pauses_as_the_grid_needs_more() -> None:
    async def main() -> None:
        async with site() as (r, trainer):
            link = trainer.link
            assert link is not None
            # Four idle servers draw 2.6 kW and the job 7.9 kW.
            await r.operate("POST", "/ebb/event", json={"watts": 9_300, "minutes": 10})
            await until(lambda: 0 < trainer.cap < 700)
            assert link.state == "training"

            await r.operate("POST", "/ebb/event", json={"watts": 5_300, "minutes": 10})
            await until(lambda: link.state == "paused")
            assert trainer.saves == [link.steps]
            await until(lambda: r.gateway.operator.watts < 5_300)
            found = await status(r)
            assert (found["state"], found["metered"]) == ("paused", True)
            assert found["saved_steps"] == found["steps"] == link.steps
            steps = link.steps
            await asyncio.sleep(0.5)
            assert link.steps == steps

            await r.operate("DELETE", "/ebb/event")
            await until(lambda: link.steps > steps + 3)
            await until(lambda: trainer.cap == 700)
            async with r.http.get(f"{r.url}/metrics") as reply:
                assert 'ebb_training_paused{job="llama"} 0.0' in await reply.text()

    asyncio.run(main())


def test_a_job_without_an_agent_is_paused_at_once_and_its_power_estimated() -> None:
    async def main() -> None:
        async with site(agent=False) as (r, trainer):
            await r.operate("POST", "/ebb/event", json={"watts": 9_300, "minutes": 10})
            await until(lambda: (link := trainer.link) is not None and link.state == "paused")
            await until(lambda: r.gateway.operator.watts < 9_300)
            assert (await status(r))["metered"] is False
            assert trainer.link is not None
            trainer.link.close()
            await until(lambda: trainer.link is not None and trainer.link.state == "training")

    asyncio.run(main())


def test_only_known_jobs_with_the_key_get_an_answer() -> None:
    async def main() -> None:
        async with site() as (r, _):
            report = {"state": "training", "steps": 1, "saved_steps": 0}
            for name, key, body, code in (
                ("llama", KEY, report, 200),
                ("llama", "wrong", report, 401),
                ("mistral", KEY, report, 404),
                ("llama", KEY, {**report, "state": "sleeping"}, 422),
            ):
                headers = {"Authorization": f"Bearer {key}"}
                path = f"{r.url}/ebb/training/{name}"
                async with r.http.post(path, json=body, headers=headers) as reply:
                    assert reply.status == code

    asyncio.run(main())


@pytest.fixture
def quick(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(training, "ASK_SECONDS", 0.05)
    monkeypatch.setattr(training, "SILENCE_SECONDS", 0.3)
    yield


def test_a_job_goes_on_if_ebb_stays_silent_after_the_event(quick: None) -> None:
    async def main() -> None:
        app = FastAPI()

        @app.post("/ebb/training/llama")
        async def pause() -> dict[str, Any]:
            return {"pause": True, "seconds_left": 0.4}

        trainer = Trainer(0.01)
        async with serving(app) as url:
            trainer.start(url)
            await until(lambda: (link := trainer.link) is not None and link.state == "paused")
            await asyncio.sleep(1)
            assert trainer.link is not None
            assert trainer.link.state == "paused"  # Ebb repeats itself.
        await until(lambda: (link := trainer.link) is not None and link.state == "training", 3)
        trainer.stop()

    asyncio.run(main())


def test_all_processes_of_a_job_do_as_the_first_one_says(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RANK", "3")
    answers = iter([False, True, True, False, False])
    saves: list[int] = []
    link = GridFriendly(
        "llama", lambda: saves.append(1), url="http://nowhere", agree=lambda _: next(answers)
    )
    link.after_step()
    assert not saves
    link.after_step()  # Waits for two more answers.
    assert saves == [1]
    assert link.saved_steps == 2
    link.after_step()
    assert saves == [1]


def test_a_crash_while_saving_leaves_the_old_checkpoint(tmp_path: Path) -> None:
    path = tmp_path / "model.pt"
    write_safely(path, lambda file: file.write(b"old") and None)

    def fail(file: Any) -> None:
        file.write(b"ne")
        raise OSError("the disk is full")

    with pytest.raises(OSError, match="full"):
        write_safely(path, fail)
    assert path.read_bytes() == b"old"
    write_safely(path, lambda file: file.write(b"new") and None)
    assert path.read_bytes() == b"new"


def test_jobs_in_the_settings() -> None:
    servers = '[[servers]]\nurl = "http://a"\n[[servers]]\nurl = "http://b"\n'
    job = (
        '[[training]]\nname = "llama"\nmachines = 2\nagents = ["http://c:9101/", "http://d:9101"]\n'
    )
    config = parse('training_key_env = "KEY"\n' + servers + job, {"KEY": "k"})
    assert config.training_key == "k"
    assert config.training == (
        TrainingConfig("llama", 2, agents=("http://c:9101", "http://d:9101")),
    )
    for wrong, message in (
        (job + job, "same name"),
        (job + "holding_watts = 9000\n", "less power"),
        (job + "color = 1\n", "unknown setting"),
        (job + 'pods = "app=train"\n', "only be found in Kubernetes"),
        (job.replace("machines = 2", "machines = 0"), "needs a machine"),
    ):
        with pytest.raises(ValueError, match=message):
            parse(servers + wrong, {})
