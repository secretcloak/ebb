"""The training jobs beside the AI servers: what they draw, and what they are told."""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import aiohttp

from ebb._engine import TrainingJobConfig, TrainingOrder, TrainingSeen
from ebb.gateway.config import Config, TrainingConfig
from ebb.gateway.machines import Agent

STATES = ("training", "saving", "paused")
_SILENCE = 10.0  # A job reports once a second. One that is silent for so long does not listen.


class LiveJob:
    def __init__(self, config: TrainingConfig, agents: Iterable[Agent]) -> None:
        self.config = config
        self.agents = list(agents)  # On its machines.
        self.order = TrainingOrder(cap=config.gpu_watts)
        self.state = "silent"
        self.steps = 0
        self.saved_steps = 0
        self._heard = -math.inf

    def simulated(self) -> TrainingJobConfig:
        """The same job, as the engine describes it."""
        job = TrainingJobConfig()
        hardware = job.hardware
        hardware.gpus = self.config.gpus
        hardware.full_cap = self.config.gpu_watts
        hardware.training_watts = self.config.watts
        hardware.holding_watts = self.config.holding_watts
        job.hardware = hardware
        job.servers = self.config.machines
        job.step_seconds = self.config.step_seconds
        job.can_slow = bool(self.config.agents or self.config.pods)
        return job

    def hear(self, state: str, steps: int, saved_steps: int) -> None:
        self.state, self.steps, self.saved_steps = state, steps, saved_steps
        self._heard = time.monotonic()

    @property
    def listens(self) -> bool:
        return time.monotonic() - self._heard < _SILENCE

    @property
    def metered(self) -> bool:
        return len(self.agents) >= self.config.machines and all(
            agent.watts is not None for agent in self.agents
        )

    @property
    def watts(self) -> float:
        """Measured on its machines, or estimated from what it last said."""
        if self.metered:
            return sum(agent.watts or 0.0 for agent in self.agents)
        if self.state == "silent":
            return 0.0  # It has never been heard of.
        if self.state == "training":
            return self.config.machines * self.simulated().hardware.watts(self.order.cap)
        return self.config.machines * self.config.holding_watts


class TrainingJobs:
    def __init__(self, config: Config, session: aiohttp.ClientSession) -> None:
        self.all = [
            LiveJob(job, (Agent(url, session, config.agent_key) for url in job.agents))
            for job in config.training
        ]

    @property
    def agents(self) -> list[Agent]:
        return [agent for job in self.all for agent in job.agents]

    @property
    def watts(self) -> float:
        return sum(job.watts for job in self.all)

    def find(self, name: str) -> LiveJob | None:
        return next((job for job in self.all if job.config.name == name), None)

    def seen(self) -> list[TrainingSeen]:
        return [TrainingSeen(job.watts, job.listens) for job in self.all]

    async def apply(self, orders: Sequence[TrainingOrder], term: int) -> bool:
        """Pass the orders on. The jobs fetch theirs, and agents limit the power of the GPUs.

        False if an agent says that another copy of the gateway has taken over.
        """
        limits = []
        for job, order in zip(self.all, orders, strict=True):
            job.order = order
            limits += [agent.limit(order.cap, job.config.gpu_watts, term) for agent in job.agents]
        return all(await asyncio.gather(*limits))

    # Another copy of the gateway that takes over has to know the jobs as well.

    def memory(self) -> dict[str, Any]:
        return {
            job.config.name: [job.state, job.steps, job.saved_steps, job.order.cap, job.order.pause]
            for job in self.all
            if job.listens
        }

    def recall(self, memory: Mapping[str, Any]) -> None:
        for job in self.all:
            if (found := memory.get(job.config.name)) is not None:
                state, steps, saved_steps, cap, pause = found
                job.hear(state, steps, saved_steps)
                job.order = TrainingOrder(cap, pause)

    def status(self) -> list[dict[str, Any]]:
        return [
            {
                "name": job.config.name,
                "state": job.state if job.listens else "silent",
                "told_to_pause": job.order.pause,
                "gpu_limit_watts": round(job.order.cap),
                "watts": round(job.watts),
                "metered": job.metered,
                "steps": job.steps,
                "saved_steps": job.saved_steps,
            }
            for job in self.all
        ]
