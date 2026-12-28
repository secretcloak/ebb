"""What the benchmark and a controller say to each other: one JSON object in every line.

The benchmark starts the controller for every event, and says first what the site is. Then it says
once in every simulated second what an operator could measure, and waits for an answer. The answer
holds what should change. Whatever it leaves out stays as it is.
"""

from __future__ import annotations

import contextlib
import json
import math
import subprocess
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol

from ebb._engine import (
    BatteryOrder,
    BuildingConfig,
    Settings,
    SiteConfig,
    SiteObservation,
    SiteOrders,
    TrainingOrder,
)
from ebb.bench import VERSION

PRIORITIES = ("urgent", "standard", "flexible")
Json = dict[str, Any]

_COUNTS = ("urgent_servers", "standard_servers", "flexible_servers", "sleeping_servers")
_CLOCKS = ("urgent_clock", "standard_clock", "flexible_clock", "draining_clock")


class EntryError(Exception):
    """The controller did something that the rules do not allow."""


class Entry(Protocol):
    def ask(self, seen: Json) -> Json: ...

    def close(self) -> None: ...


def _public(thing: object) -> Json:
    out: Json = {}
    for name in dir(thing):
        value = getattr(thing, name)
        if not name.startswith("_") and isinstance(value, (bool, int, float)):
            out[name] = value
    return out


def describe(site: SiteConfig) -> Json:
    """The first message: everything about the site that its operator knows."""
    fleet = _public(site.fleet)
    del fleet["seed"]  # It would tell which requests are going to come.
    fleet["hardware"] = _public(site.fleet.hardware)
    fleet["limits"] = _public(site.fleet.limits)
    building: BuildingConfig | None = site.building
    return {
        "ebb_bench": VERSION,
        "fleet": fleet,
        "training": [_public(job) | {"hardware": _public(job.hardware)} for job in site.training],
        "building": _public(building) if building is not None else None,
        "battery": _public(site.battery) if site.battery is not None else None,
    }


def report(seen: SiteObservation, watts: float, event: Json | None) -> Json:
    """The message of every second. ``watts`` is what the meter of the whole site says."""
    serving = seen.serving
    totals = {name: _public(total) for name, total in zip(PRIORITIES, serving.totals, strict=True)}
    return {
        "now": serving.now,
        "watts": watts,
        "event": event,
        "serving": {
            "watts": serving.watts,
            "working": serving.working,
            "asleep": serving.asleep,
            "held": serving.held,
            "totals": totals,
        },
        "training": [{"watts": job.watts, "listens": job.listens} for job in seen.training],
        "building": _public(seen.building),
        "battery": _public(seen.battery),
    }


def _number(value: object, name: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise EntryError(f"{name} has to be a number from {low:g} to {high:g}, not {value!r}")
    return float(value)


def _object(value: object, name: str, allowed: Sequence[str]) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise EntryError(f"{name} has to be an object, not {value!r}")
    if unknown := set(value) - set(allowed):
        raise EntryError(f"{name} has no {sorted(unknown)[0]!r}")
    return value


class Orders:
    """What a controller has asked for so far."""

    def __init__(self, site: SiteConfig) -> None:
        self._servers = site.fleet.servers
        self._warmest = 0.0 if site.building is None else site.building.most_warmer_kelvin
        self._jobs = [job.hardware for job in site.training]
        self._has_battery = site.battery is not None
        self._serving: dict[str, float | bool] = {"pooled": False, "flexible_per_second": -1.0}
        self._serving |= dict.fromkeys(_COUNTS, 0) | dict.fromkeys(_CLOCKS, 1.0)
        self._training = [TrainingOrder(job.full_cap, False) for job in self._jobs]
        self._warmer = 0.0
        self._battery = BatteryOrder()

    def update(self, answer: Json, lowest_clock: float) -> SiteOrders:
        """Take over what an answer changes. Raise EntryError if something is not possible."""
        given = _object(answer, "the answer", ("serving", "training", "warmer_kelvin", "battery"))
        changed = None
        if "serving" in given:
            serving = _object(given["serving"], "serving", tuple(self._serving))
            for name, value in serving.items():
                if name == "pooled":
                    if not isinstance(value, bool):
                        raise EntryError(f"pooled has to be true or false, not {value!r}")
                    self._serving[name] = value
                elif name in _COUNTS:
                    self._serving[name] = int(_number(value, name, 0, self._servers))
                elif name in _CLOCKS:
                    self._serving[name] = _number(value, name, lowest_clock, 1)
                else:
                    self._serving[name] = _number(value, name, -1, 1e9)
            changed = Settings()
            for name, kept in self._serving.items():
                setattr(changed, name, kept)
        if "training" in given:
            orders = given["training"]
            if not isinstance(orders, list) or len(orders) != len(self._jobs):
                raise EntryError(f"training has to be a list of {len(self._jobs)} orders")
            for i, (order, job) in enumerate(zip(orders, self._jobs, strict=True)):
                told = _object(order, "an order for training", ("cap", "pause"))
                pause = told.get("pause", self._training[i].pause)
                if not isinstance(pause, bool):
                    raise EntryError(f"pause has to be true or false, not {pause!r}")
                cap = told.get("cap", self._training[i].cap)
                cap = _number(cap, "cap", job.lowest_cap, job.full_cap)
                self._training[i] = TrainingOrder(cap, pause)
        if "warmer_kelvin" in given:
            self._warmer = _number(given["warmer_kelvin"], "warmer_kelvin", 0, self._warmest)
        if "battery" in given:
            if not self._has_battery:
                raise EntryError("this site has no battery")
            told = _object(given["battery"], "battery", ("cover_above", "charge_below"))
            above = told.get("cover_above", self._battery.cover_above)
            above = math.inf if above is None else _number(above, "cover_above", 0, math.inf)
            below = told.get("charge_below", self._battery.charge_below)
            self._battery = BatteryOrder(above, _number(below, "charge_below", 0, 1e12))
        return SiteOrders(changed, self._training, self._warmer, self._battery)

    def without_job(self, deaf: int, does: TrainingOrder, orders: SiteOrders) -> SiteOrders:
        """The same orders, if one training job goes on as it ``does``."""
        training = list(orders.training)
        training[deaf] = does
        return SiteOrders(orders.serving, training, orders.warmer_kelvin, orders.battery)


class Program:
    """A controller that runs as a program of its own, in any language."""

    def __init__(self, command: Sequence[str], site: Json) -> None:
        self._process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1
        )
        self.ask(site)

    def ask(self, seen: Json) -> Json:
        process = self._process
        assert process.stdin is not None and process.stdout is not None
        try:
            process.stdin.write(json.dumps(seen, separators=(",", ":")) + "\n")
            process.stdin.flush()
            line = process.stdout.readline()
        except BrokenPipeError:
            line = ""
        if not line:
            raise EntryError("the controller stopped")
        try:
            answer = json.loads(line)
        except ValueError:
            raise EntryError(f"this answer is not JSON: {line[:100]!r}") from None
        if not isinstance(answer, dict):
            raise EntryError(f"an answer has to be an object, not {line[:100]!r}")
        return answer

    def close(self) -> None:
        assert self._process.stdin is not None and self._process.stdout is not None
        with contextlib.suppress(BrokenPipeError):  # It may have ended before it read everything.
            self._process.stdin.close()
        try:
            self._process.wait(5)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()
        self._process.stdout.close()


class Function:
    """A controller in the same program, for tests and for the entries that come with Ebb."""

    def __init__(self, make: Callable[[Json], Callable[[Json], Json]], site: Json) -> None:
        self._step = make(site)

    def ask(self, seen: Json) -> Json:
        return self._step(seen)

    def close(self) -> None:
        pass


def serve(make: Callable[[Json], Callable[[Json], Json]]) -> None:
    """Play a controller over standard input and output, for entries that are written in Python."""
    step = make(json.loads(input()))
    print("{}", flush=True)
    while True:
        try:
            line = input()
        except EOFError:
            return
        print(json.dumps(step(json.loads(line))), flush=True)
