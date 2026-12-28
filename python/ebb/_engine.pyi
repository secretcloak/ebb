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
