"""A battery next to the machines, which reports here and learns when to help."""

from __future__ import annotations

import math
import time
from collections.abc import Mapping
from typing import Any

from ebb._engine import BatteryConfig, BatteryOrder, BatterySeen
from ebb.gateway.config import BatterySettings

_SILENCE = 30.0  # After this long without a report, it counts as gone.


class LiveBattery:
    """What the battery reports, and the levels of site power at which it helps and charges."""

    def __init__(self, settings: BatterySettings) -> None:
        self.settings = settings
        self._watts = 0.0
        self._left = 0.0  # In joules.
        self._full = True
        self._heard = -math.inf
        self.order = BatteryOrder()

    def simulated(self) -> BatteryConfig:
        """The same battery, as the engine describes it."""
        battery = BatteryConfig(self.settings.most_watts, self.settings.capacity_watt_hours * 3600)
        if self.settings.own_watts is not None:
            battery.own_share = self.settings.own_watts / self.settings.most_watts
        return battery

    def hear(self, watts: float, left_watt_hours: float, full: bool) -> None:
        self._watts, self._left, self._full = watts, left_watt_hours * 3600, full
        self._heard = time.monotonic()

    @property
    def reports(self) -> bool:
        return time.monotonic() - self._heard < _SILENCE

    @property
    def seen(self) -> BatterySeen:
        return BatterySeen(self._watts, self._left, self._full) if self.reports else BatterySeen()

    @property
    def watts(self) -> float:
        """What it adds to the power of the site, less than zero while it helps."""
        return self._watts if self.reports else 0.0

    def orders(self) -> dict[str, float | None]:
        cover = self.order.cover_above
        return {
            "cover_above_watts": cover if math.isfinite(cover) else None,
            "charge_below_watts": self.order.charge_below,
        }

    # Another copy of the gateway that takes over has to know this as well.

    def memory(self) -> list[Any] | None:
        if not self.reports:
            return None
        return [self._watts, self._left / 3600, self._full, *self.orders().values()]

    def recall(self, memory: list[Any] | None) -> None:
        if memory is None:
            return
        watts, left, full, cover, charge = memory
        self.hear(watts, left, full)
        self.order = BatteryOrder(math.inf if cover is None else cover, charge)

    def status(self) -> Mapping[str, Any]:
        return {
            "watts": round(self.watts),
            "left_watt_hours": round(self._left / 3600),
            "full": self._full,
            "reports": self.reports,
            **self.orders(),
        }
