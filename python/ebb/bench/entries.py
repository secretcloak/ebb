"""The entries that come with Ebb. Each speaks the same protocol as one from outside.

python -m ebb.bench.entries planner
"""

from __future__ import annotations

import sys
from collections.abc import Callable

import numpy as np

from ebb._engine import (
    BatteryConfig,
    BatterySeen,
    BuildingConfig,
    BuildingPower,
    FleetConfig,
    Observation,
    Settings,
    SiteConfig,
    SiteController,
    SiteControllerConfig,
    SiteOrders,
    Totals,
    TrainingJobConfig,
    TrainingSeen,
)
from ebb.bench.protocol import PRIORITIES, Json, serve
from ebb.bench.rivals import RIVALS
from ebb.forecast import DAY, Load
from ebb.promise import PowerModel, PromiseEngine, Service

Step = Callable[[Json], Json]

_SETTINGS = (
    "pooled",
    "urgent_servers",
    "standard_servers",
    "flexible_servers",
    "sleeping_servers",
    "urgent_clock",
    "standard_clock",
    "flexible_clock",
    "draining_clock",
    "flexible_per_second",
)


def _fill(thing: object, numbers: Json) -> None:
    for name, value in numbers.items():
        if not isinstance(value, dict):
            setattr(thing, name, value)


def site_of(message: Json) -> SiteConfig:
    """The site that the first message describes."""
    site = SiteConfig()
    fleet = site.fleet
    _fill(fleet, message["fleet"])
    _fill(fleet.hardware, message["fleet"]["hardware"])
    _fill(fleet.limits, message["fleet"]["limits"])
    jobs = []
    for told in message["training"]:
        job = TrainingJobConfig()
        _fill(job, told)
        _fill(job.hardware, told["hardware"])
        jobs.append(job)
    site.training = jobs
    if message["building"] is not None:
        building = BuildingConfig()
        _fill(building, message["building"])
        site.building = building
    if message["battery"] is not None:
        battery = BatteryConfig(1, 1)
        _fill(battery, message["battery"])
        site.battery = battery
    return site


def _as_json(orders: SiteOrders, battery: bool) -> Json:
    out: Json = {
        "training": [{"cap": order.cap, "pause": order.pause} for order in orders.training],
        "warmer_kelvin": orders.warmer_kelvin,
    }
    if orders.serving is not None:
        out["serving"] = {name: getattr(orders.serving, name) for name in _SETTINGS}
    if battery:
        above = orders.battery.cover_above
        out["battery"] = {
            "cover_above": None if above == float("inf") else above,
            "charge_below": orders.battery.charge_below,
        }
    return out


def _ebb(
    plan_ahead: bool, agreed: tuple[float, float, float] = (1, 1, 1)
) -> Callable[[Json], Step]:
    def make(message: Json) -> Step:
        site = site_of(message)
        config = SiteControllerConfig()
        config.plan_ahead = plan_ahead
        limits = config.serving.limits
        limits.urgent_agreed, limits.standard_agreed, limits.flexible_agreed = agreed
        controller = SiteController(config, site)
        settings = Settings()
        target: float | None = None

        def step(seen: Json) -> Json:
            nonlocal settings, target
            event = seen["event"]
            if event is not None and event["watts"] != target:
                target = event["watts"]
                controller.start_event(seen["now"], event["watts"], event["ends"] - seen["now"])
            serving = seen["serving"]
            orders = controller.step(
                Observation(
                    seen["now"],
                    1.0,
                    serving["watts"],
                    serving["working"],
                    serving["asleep"],
                    serving["held"],
                    settings,
                    [Totals(**serving["totals"][name]) for name in PRIORITIES],
                ),
                [TrainingSeen(job["watts"], job["listens"]) for job in seen["training"]],
                BuildingPower(seen["building"]["losses"], seen["building"]["cooling"]),
                BatterySeen(**seen["battery"]),
            )
            settings = orders.serving or settings
            return _as_json(orders, site.battery is not None)

        return step

    return make


def _rival(make: Callable[[SiteConfig], Step]) -> Callable[[Json], Step]:
    return lambda message: make(site_of(message))


def nothing(_: Json) -> Step:
    """Ignores the grid. It shows what the events would be without any controller."""
    return lambda _: {}


def everything(message: Json) -> Step:
    """Stops all work that can wait, whatever the grid asks for."""
    jobs = len(message["training"])
    asked = False

    def step(seen: Json) -> Json:
        nonlocal asked
        if (seen["event"] is not None) == asked:
            return {}
        asked = not asked
        return {
            "training": [{"pause": asked}] * jobs,
            "serving": {"flexible_per_second": 0 if asked else -1},
        }

    return step


def _promise(margin: bool) -> Callable[[Json], Step]:
    """Ebb's promises, or the bare forecast below them."""

    def make(_: Json) -> Step:
        model = PowerModel(FleetConfig())

        def step(seen: Json) -> Json:
            services = [
                Service(
                    told["mix"],
                    Load(
                        told["start"],
                        np.array(told["requests"]),
                        np.array(told["prompt_tokens"]),
                        np.array(told["answer_tokens"]),
                    ),
                )
                for told in seen["services"]
            ]
            held = np.array(seen["lowest_watts"])
            engine = PromiseEngine(model, services, held, seen["record_start"])
            promise = engine.promise(seen["now"], seen["seconds"], seen["confidence"])
            if promise is None:
                return {"watts": None}
            return {"watts": promise.watts if margin else promise.forecast_watts}

        return step

    return make


def yesterday(_: Json) -> Step:
    """Promises what would have been possible at the same time of the day before."""

    def step(seen: Json) -> Json:
        first = (seen["start"] - seen["record_start"]) // seen["step_seconds"] - DAY
        window = seen["lowest_watts"][first : first + seen["seconds"] // seen["step_seconds"]]
        return {"watts": max(window)}

    return step


PROMISES: dict[str, Callable[[Json], Step]] = {
    "ebb": _promise(margin=True),
    "forecast": _promise(margin=False),
    "yesterday": yesterday,
}
ENTRIES: dict[str, Callable[[Json], Step]] = {
    "planner": _ebb(plan_ahead=True),
    "agreed": _ebb(plan_ahead=True, agreed=(1.1, 1.4, 4.0)),
    "simple": _ebb(plan_ahead=False),
    "everything": everything,
    "nothing": nothing,
    **{name: _rival(make) for name, make in RIVALS.items()},
}

if __name__ == "__main__":
    serve((ENTRIES | PROMISES)[sys.argv[1]])
