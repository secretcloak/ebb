"""Check the simulated server against published measurements of a real one.

The measurements come from two sources that have nothing to do with each other:

* Vercellino and others, https://arxiv.org/abs/2604.07345, measured a server with four H100 GPUs
  running Llama 3 70B in vLLM. The points were read from the paper's vector figures 9, 11 and 12.
* NVIDIA published the throughput of TensorRT-LLM 0.20 on four H100 GPUs with Llama 3.3 70B.

Speed was fitted to the first source. Power was fitted only to its *offline* runs, where every
prompt is sent at once, so its *online* runs are a fair test of the power model.
"""

from __future__ import annotations

import csv
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import numpy.typing as npt

from ebb._engine import Hardware, ServingLimits, run_server

if TYPE_CHECKING:
    from ebb._engine import ServerRun

FloatArray = npt.NDArray[np.float64]

_SAMPLE_SECONDS = 0.25
_PROMPTS = 1000

# Reading one prompt took about 5 ms in these runs. The number of prompt tokens was not published,
# so the runs are repeated with the size that takes 5 ms at the simulator's prompt speed.
_PROMPT_TOKENS = 100

# Answer lengths were not published either, only their upper limit. These medians, with a spread
# (sigma of the logarithm) of 0.6, were fitted to the measured throughput.
ANSWER_MEDIANS = {"coding": 147.0, "conversation": 211.0}
_ANSWER_SIGMA = 0.6

# Prompt tokens, answer tokens, and measured answer tokens per second.
TENSORRT_THROUGHPUT = (
    (128, 2048, 11_464.94),
    (500, 2000, 9_903.53),
    (1000, 1000, 7_435.65),
    (2048, 128, 1_213.33),
    (5000, 500, 1_552.68),
    (20_000, 2000, 903.66),
)


@dataclass(frozen=True)
class Offline:
    max_output_tokens: int
    prompts: int
    power_kw: float
    time_s: float


@dataclass(frozen=True)
class Online:
    max_output_tokens: int
    rate_rps: float
    coding_ktok_s: float
    conversation_ktok_s: float
    coding_latency_s: float
    conversation_latency_s: float
    power_kw: float
    time_s: float


@dataclass(frozen=True)
class OnlineResult:
    """Simulated values for one online setting, in the units of the measurement."""

    power_kw: float
    latency_s: dict[str, float]
    ktok_s: dict[str, float]


def _rows(path: Path) -> Iterator[dict[str, float]]:
    with path.open(newline="") as file:
        for row in csv.DictReader(file):
            yield {name: float(value) for name, value in row.items()}


def load_offline(folder: Path) -> list[Offline]:
    return [
        Offline(int(r["max_output_tokens"]), int(r["prompts"]), r["power_kw"], r["time_s"])
        for r in _rows(folder / "h100-llama70b-offline.csv")
    ]


def load_online(folder: Path) -> list[Online]:
    return [
        Online(int(r.pop("max_output_tokens")), **r)
        for r in _rows(folder / "h100-llama70b-online.csv")
    ]


# Four 80 GB GPUs, 90% usable, less 70 GB of 8-bit model weights, at 164 kB per token for this
# model's 8-bit attention memory (80 layers x 2 x 8 heads x 128 numbers).
_TENSORRT_MEMORY_TOKENS = 1_330_000


def _limits(max_running: int, memory_tokens: int) -> ServingLimits:
    limits = ServingLimits()
    limits.max_running = max_running
    limits.memory_tokens = memory_tokens
    limits.prompt_tokens_per_round = 8192
    return limits


# The simulator reserves memory for a whole answer at the start, vLLM as the answer grows. The vLLM
# runs show no sign of a memory limit, so theirs is lifted.
_VLLM_LIMITS = _limits(max_running=512, memory_tokens=10_000_000)


def _run(
    hardware: Hardware,
    limits: ServingLimits,
    arrival: FloatArray,
    prompt_tokens: float,
    answer: FloatArray,
) -> ServerRun:
    prompt = np.full(len(arrival), float(prompt_tokens))
    return run_server(hardware, limits, arrival, prompt, answer, _SAMPLE_SECONDS)


def simulate_offline(hardware: Hardware, setting: Offline) -> tuple[float, float]:
    """Return the average power in kW and the time in seconds."""
    n = setting.prompts
    answer = np.full(n, float(setting.max_output_tokens))
    run = _run(hardware, _VLLM_LIMITS, np.zeros(n), _PROMPT_TOKENS, answer)
    return float(run["watts"].mean()) / 1e3, float(run["finish"].max())


def simulate_online(
    hardware: Hardware, setting: Online, medians: dict[str, float] | None = None
) -> OnlineResult:
    """Send 1,000 prompts at random moments, for both data sets, as the measurement did."""
    rng = np.random.default_rng(0)
    gaps, spread = rng.exponential(1, _PROMPTS), rng.normal(0, _ANSWER_SIGMA, _PROMPTS)
    power, latency, throughput = [], {}, {}
    for name, median in (medians or ANSWER_MEDIANS).items():
        answer = np.clip(np.rint(median * np.exp(spread)), 1, setting.max_output_tokens)
        arrival = np.cumsum(gaps) / setting.rate_rps
        run = _run(hardware, _VLLM_LIMITS, arrival, _PROMPT_TOKENS, answer)
        power.append(float(run["watts"].mean()) / 1e3)
        latency[name] = float((run["finish"] - run["arrival"]).mean())
        throughput[name] = float(answer.sum() / run["finish"].max()) / 1e3
    return OnlineResult(sum(power) / len(power), latency, throughput)


def simulate_throughput(hardware: Hardware, prompt_tokens: int, answer_tokens: int) -> float:
    """Return answer tokens per second when requests are always waiting."""
    requests = 3000
    limits = _limits(max_running=2048, memory_tokens=_TENSORRT_MEMORY_TOKENS)
    answer = np.full(requests, float(answer_tokens))
    run = _run(hardware, limits, np.zeros(requests), prompt_tokens, answer)
    return requests * answer_tokens / float(run["finish"].max())
