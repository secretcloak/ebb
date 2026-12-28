"""What an OpenADR 3 event asks of a data center: how much power, and when.

OpenADR is the open standard that grid operators use to ask their customers for less power. This
module covers the meaning of an event. ``ebb.gateway.grid_link`` does the talking.

The rules come from the OpenADR 3.1.0 definition and user guide, mostly sections 7.3 and 8.10.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import pairwise
from typing import Any

# Payload types that limit power, from the most to the least specific.
LIMIT = "IMPORT_CAPACITY_LIMIT"  # The most that the site may draw.
SETPOINT = "DISPATCH_SETPOINT"  # The power to draw.
RELATIVE = "DISPATCH_SETPOINT_RELATIVE"  # A change from usual. Negative means less.

_WATTS = {"W": 1.0, "KW": 1e3, "MW": 1e6}
_PERCENT = {"PERCENT", "PERCENTAGE", "%"}
_FOREVER = "P9999Y"
_DURATION = re.compile(
    r"(-?)P(?=\d|T\d)(?:(\d+)Y)?(?:(\d+)M)?(?:(\d+)W)?(?:(\d+)D)?"
    r"(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?"
)
# Years and months have no fixed length. The guide advises against them, except for "for ever".
_UNIT_SECONDS = (365 * 86_400, 30 * 86_400, 7 * 86_400, 86_400, 3600, 60, 1)


def parse_duration(text: str) -> float:
    """Seconds in an ISO 8601 duration. ``P9999Y`` stands for infinity."""
    if text == _FOREVER:
        return math.inf
    match = _DURATION.fullmatch(text)
    if match is None:
        raise ValueError(f"{text!r} is not a duration")
    sign, *parts = match.groups()
    seconds = sum(float(part or 0) * unit for part, unit in zip(parts, _UNIT_SECONDS, strict=True))
    return -seconds if sign else seconds


def parse_time(text: str) -> float:
    """Unix time of an RFC 3339 date and time. Without a zone, it is taken as UTC."""
    moment = datetime.fromisoformat(re.sub(r"[Zz]$", "+00:00", text))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.timestamp()


def format_time(moment: float, precision: str = "seconds") -> str:
    text = datetime.fromtimestamp(moment, timezone.utc).isoformat(timespec=precision)
    return text.replace("+00:00", "Z")


def _means_now(start: str | None) -> bool:
    return start is not None and start.startswith("0001-01-01")


@dataclass(frozen=True)
class Period:
    """One interval of an event, in Unix time."""

    interval: int
    start: float
    end: float
    payloads: Sequence[Mapping[str, Any]] = ()


def periods(event: Mapping[str, Any], seen: float, shift: float = 0.0) -> list[Period]:
    """When each interval of an event applies, for a client that first saw the event at ``seen``.

    ``shift`` is the random delay that the event may ask for. An event that repeats is given once.
    """
    default = event.get("intervalPeriod") or {}
    intervals = event.get("intervals")
    if not intervals:
        raise ValueError("the event has no intervals")
    found: list[Period] = []
    for interval in intervals:
        own = interval.get("intervalPeriod") or {}
        start = own.get("start")
        if start is not None and not _means_now(start):
            begins = parse_time(start) + shift
        elif found:
            begins = found[-1].end
        elif (first := default.get("start")) is not None and not _means_now(first):
            begins = parse_time(first) + shift
        elif start is not None or first is not None:
            begins = seen
        else:
            raise ValueError("the event does not say when it starts")
        length = own.get("duration") or default.get("duration") or "PT0S"
        ends = begins + max(0.0, parse_duration(length))
        found.append(Period(interval["id"], begins, ends, interval.get("payloads") or ()))
    if event.get("duration") and (whole := parse_duration(event["duration"])) > 0:
        last = found[0].start + whole
        found = [
            Period(p.interval, p.start, min(p.end, last), p.payloads)
            for p in found
            if p.start < last
        ]
    return found


@dataclass(frozen=True)
class Order:
    """How much power may be drawn until ``end``."""

    kind: str
    value: float
    units: str
    end: float

    def watts(self, usual: float) -> float:
        """The limit in watts for a site that usually draws ``usual`` watts."""
        if self.kind == RELATIVE:
            change = (
                usual * self.value / 100
                if self.units in _PERCENT
                else self.value * _WATTS[self.units]
            )
            return max(0.0, usual + change)
        return self.value * _WATTS[self.units]


class Limits:
    """The power limits in an event."""

    def __init__(self, event: Mapping[str, Any], seen: float, shift: float = 0.0) -> None:
        units = {
            descriptor.get("payloadType"): descriptor.get("units")
            for descriptor in event.get("payloadDescriptors") or ()
        }
        self.id = str(event.get("id"))
        priority = event.get("priority")
        self.priority = math.inf if priority is None else float(priority)
        self.periods = periods(event, seen, shift)
        self._orders: list[tuple[float, Order]] = []
        for period in self.periods:
            self._orders += self._read(period, units)
        for (_, before), (start, _) in pairwise(self._orders):
            if start < before.end:
                raise ValueError("the intervals of the event overlap")
        self.start = self.periods[0].start
        self.end = self._cycle_end = self.periods[-1].end
        if event.get("duration") and (whole := parse_duration(event["duration"])) > 0:
            self.end = self.start + whole

    @staticmethod
    def _read(period: Period, units: Mapping[Any, Any]) -> list[tuple[float, Order]]:
        payloads = {payload.get("type"): payload.get("values") for payload in period.payloads}
        kind = next((kind for kind in (LIMIT, SETPOINT, RELATIVE) if payloads.get(kind)), None)
        if kind is None or period.end <= period.start:
            return []
        unit = str(units.get(kind) or "KW").upper()
        if unit not in _WATTS and not (kind == RELATIVE and unit in _PERCENT):
            raise ValueError(f"{kind} in {unit} is not a limit on power")
        values = payloads[kind] or []
        orders = []
        # Several values share the interval equally.
        step = (period.end - period.start) / len(values)
        for i, value in enumerate(values):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{value!r} is not a number")
            if not math.isfinite(value):
                raise ValueError(f"{value!r} is not a usable number")
            if value < 0 and kind != RELATIVE:
                raise ValueError(f"{kind} is negative")
            start = period.start + (i * step if i else 0.0)
            orders.append((start, Order(kind, float(value), unit, start + step)))
        return orders

    def at(self, moment: float) -> Order | None:
        """What applies at this moment, if anything."""
        if not self.start <= moment < self.end:
            return None
        turns = 0.0
        cycle = self._cycle_end - self.start
        if moment >= self._cycle_end:
            if cycle <= 0:
                return None
            turns = (moment - self.start) // cycle * cycle
        for start, order in self._orders:
            if start <= moment - turns < order.end:
                return Order(order.kind, order.value, order.units, min(order.end + turns, self.end))
        return None

    def ends_after(self, moment: float, most: float) -> float:
        """How many seconds there will still be a limit without a break, up to ``most``."""
        end = moment
        while end - moment < most and (order := self.at(end)) is not None:
            end = order.end
        return min(most, end - moment)
