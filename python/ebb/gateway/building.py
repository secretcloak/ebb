"""The building around the machines: what it loses and what it takes to cool them."""

from __future__ import annotations

import math
import time
from collections.abc import Mapping
from typing import Any

from ebb._engine import Building, BuildingConfig, BuildingPower
from ebb.gateway.config import BuildingSettings

_SILENCE = 30.0  # After this long without a reading, the power is estimated.


class LiveBuilding:
    """Its power as the building management system reports it, or an estimate.

    The estimate comes from the engine's model of a building. It runs all the time next to the real
    one, so it knows that cooling follows the machines minutes later.
    """

    def __init__(self, settings: BuildingSettings) -> None:
        self.settings = settings
        self._model = Building(self.simulated())
        self._losses: float | None = None
        self._cooling = 0.0
        self._heard = -math.inf
        self.power = BuildingPower()
        self.warmer_kelvin = 0.0  # How much warmer than usual the cooling water may be.

    def simulated(self) -> BuildingConfig:
        """The same building, as the engine describes it."""
        building = BuildingConfig()
        for name, value in self.settings.numbers().items():
            setattr(building, name, value)
        return building

    def hear(self, cooling: float, losses: float | None) -> None:
        self._cooling, self._losses = cooling, losses
        self._heard = time.monotonic()

    @property
    def metered(self) -> bool:
        return time.monotonic() - self._heard < _SILENCE

    def measure(self, seconds: float, machines: float) -> None:
        """Look at the last ``seconds``, in which the machines drew this much."""
        if machines <= 0:
            return  # Nothing is known yet, and the water should not start cold.
        estimate = self._model.advance(max(0.1, round(seconds, 1)), machines)
        if self.metered:
            losses = estimate.losses if self._losses is None else self._losses
            self.power = BuildingPower(losses, self._cooling)
        else:
            self.power = estimate

    def allow_warmer(self, kelvin: float) -> None:
        """Pass this on with the next answer. Without anybody who listens, nothing changes."""
        self.warmer_kelvin = kelvin if self.metered else 0.0
        self._model.allow_warmer(self.warmer_kelvin)

    # Another copy of the gateway that takes over has to know this as well.

    def memory(self) -> list[float | None] | None:
        return [self._cooling, self._losses, self.warmer_kelvin] if self.metered else None

    def recall(self, memory: list[Any] | None) -> None:
        if memory is None:
            return
        cooling, losses, kelvin = memory
        self.hear(cooling, losses)
        self.allow_warmer(kelvin)

    def status(self) -> Mapping[str, Any]:
        return {
            "cooling_watts": round(self.power.cooling),
            "losses_watts": round(self.power.losses),
            "metered": self.metered,
            "warmer_kelvin": round(self.warmer_kelvin, 2),
        }
