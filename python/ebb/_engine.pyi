import enum
from typing import TypedDict

import numpy as np
import numpy.typing as npt

__version__: str

def mix64(value: int) -> int: ...

class ServiceRecording:
    @property
    def name(self) -> str: ...
    @property
    def start(self) -> int: ...
    @property
    def mix(self) -> list[float]: ...
    @property
    def counts(self) -> npt.NDArray[np.uint32]: ...

class Replay:
    @staticmethod
    def parse(data: bytes) -> Replay: ...
    @property
    def bin_seconds(self) -> int: ...
    @property
    def services(self) -> list[ServiceRecording]: ...
    @property
    def common_start(self) -> int: ...
    @property
    def common_end(self) -> int: ...

class Requests(TypedDict):
    arrival: npt.NDArray[np.float64]
    context_tokens: npt.NDArray[np.uint16]
    generated_tokens: npt.NDArray[np.uint16]
    priority: npt.NDArray[np.uint8]
    service: npt.NDArray[np.uint8]

class Playback:
    def __init__(self, replay: Replay, start: int, scale: float = 1.0, seed: int = 0) -> None: ...
    def take_until(self, until: float) -> Requests: ...

class Hardware:
    gpus: int
    round_seconds: float
    seconds_per_running: float
    seconds_per_prompt_token: float
    sleeping_watts: float
    idle_watts: float
    answering_low_watts: float
    answering_high_watts: float
    answering_midpoint: float
    answering_steepness: float
    prompt_watts: float
    fixed_watts: float
    linear_share: float
    lowest_clock: float
    free_clock: float
    compute_bound_running: float
    wake_seconds: float
    def __init__(self) -> None: ...
    def answering_watts(self, running: float, clock: float = 1.0) -> float: ...
    def prompt_reading_watts(self, clock: float = 1.0) -> float: ...

class ServingLimits:
    max_running: int
    prompt_tokens_per_round: int
    memory_tokens: int
    def __init__(self) -> None: ...

class ServerRun(TypedDict):
    watts: npt.NDArray[np.float64]
    running: npt.NDArray[np.float64]
    arrival: npt.NDArray[np.float64]
    first_token: npt.NDArray[np.float64]
    finish: npt.NDArray[np.float64]
    generated_tokens: npt.NDArray[np.float64]

def run_server(
    hardware: Hardware,
    limits: ServingLimits,
    arrival: npt.NDArray[np.float64],
    prompt: npt.NDArray[np.float64],
    answer: npt.NDArray[np.float64],
    sample_seconds: float = 1.0,
) -> ServerRun: ...

class Priority(enum.Enum):
    URGENT = 0
    STANDARD = 1
    FLEXIBLE = 2

class Histogram:
    @property
    def count(self) -> int: ...
    def mean(self) -> float: ...
    def quantile(self, q: float) -> float: ...

class ServiceQuality:
    @property
    def arrived(self) -> int: ...
    @property
    def answered_tokens(self) -> int: ...
    @property
    def first_token(self) -> Histogram: ...
    @property
    def total(self) -> Histogram: ...

class FleetConfig:
    servers: int
    hardware: Hardware
    limits: ServingLimits
    traffic_scale: float
    seed: int
    def __init__(self) -> None: ...

class Fleet:
    def __init__(self, config: FleetConfig, replay: Replay, start: int) -> None: ...
    def advance(self, seconds: float) -> float: ...
    def twin(self) -> Fleet: ...
    def quality(self, priority: Priority) -> ServiceQuality: ...
    def clear_quality(self) -> None: ...
    @property
    def now(self) -> float: ...
    @property
    def unfinished(self) -> int: ...
