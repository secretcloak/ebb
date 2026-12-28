"""How large a data center can a power network carry, and how much larger if it can cut its power?

Grid operators run their network so that any single line may fail at any moment without another one
being overloaded. A data center that keeps drawing its power whatever happens has to fit into what
that leaves. If its power falls within a minute whenever a line fails, only the smaller demand has
to fit in then, and the lines can be used more on every normal day.

`Planner` finds the cheapest generation that keeps to these rules, and the largest data center for
which there is one. It works with a linear model, checks every failure with the full equations of
`ebb._engine.Network`, and tightens the limits until those agree.

Needs SciPy: ``pip install ebb-grid[network]``.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field

import numpy as np
import numpy.typing as npt
from scipy.optimize import linprog

from ebb._engine import Generator, Network, PowerFlow
from ebb.network import Region

Array = npt.NDArray[np.float64]

# Until the cut is there, a line may carry this much of its limit. PJM gives its operators 15
# minutes to get an overload below the emergency limit, and 5 above its highest one, "load dump".
AT_FIRST = 1.25

# The lowest voltage, as a share of the usual one, after a line has failed, and until the cut is
# there. These are PJM's "emergency low" and "load dump low". Where the voltage would be lower even
# without a data center, it may fall a little more.
LOWEST_VOLTAGE = 0.92
LOWEST_AT_FIRST = 0.90

RESERVE = 1.1  # Power plants that run could together give this much of the demand.
WIND = 0.3  # The share of their highest power that wind farms give.
LOSSES = 0.012  # Of the demand, in the linear model.
REACTIVE = 0.2  # Megavars that a data center takes for each megawatt.
SUPPORT = 100.0  # Megavars that its own equipment can give or take to hold the voltage.
ROOM = 0.001  # Of a limit, which a tightened one leaves so that few rounds are needed.

LITTLE_VOLTAGE = 0.02
CLOSEST_SIZE = 1.0  # Megawatts.

HOLDING = 1e-6  # Megawatts, so that the equipment for the voltage counts as running.
NOTHING = -1  # Has failed.


@dataclass(frozen=True)
class Failure:
    """What the full equations say about one failed line."""

    branch: int | None  # None: nothing has failed.
    at_first: PowerFlow
    after_cut: PowerFlow


@dataclass(frozen=True)
class Schedule:
    """What the power plants give in an hour."""

    generation: list[float]
    megawatts: float  # Of the data center.
    cut: float  # The share of it that it can cut.
    cost: float  # Dollars for the hour.
    highest_at_first: float = 0.0  # Share of its limit that any line carries when another fails.
    highest_after_cut: float = 0.0
    lowest_voltage: float = 1.0


@dataclass
class _Limits:
    """How much tighter the limits of the linear model are, so that the full equations agree.

    A key is a line, the place of a failed one among all, and whether the power is cut by then.
    """

    factors: dict[tuple[int, int, bool], float] = field(default_factory=dict)

    def factor(self, key: tuple[int, int, bool]) -> float:
        return self.factors.get(key, 1.0)


class Planner:
    """Plans the generation of one hour, with a data center at a bus."""

    def __init__(self, region: Region, hour: int, bus: int, room: float = 500.0) -> None:
        config = region.config
        self.region, self.bus = region, bus
        supported = region.settings()
        supported.generators = [*supported.generators, Generator(bus, 1.0, 0.0, SUPPORT, -SUPPORT)]
        self.network = Network(supported)
        self.load = region.load(hour)
        self.limit = np.array([branch.limit for branch in config.branches])
        self._own = self.load[bus].copy()
        for i, (megawatts, megavars) in enumerate(self.load):
            self.network.set_demand(i, megawatts, megavars)

        # Plants run from the cheapest on until there is enough for the load and a data center.
        plants = region.plants
        self._most = np.array([p.most * (WIND if p.fuel == "wind" else 1) for p in plants])
        self._least = np.array([0.0 if p.fuel == "wind" else p.least for p in plants])
        self._price = np.array([p.cost[1] + p.cost[0] * p.most for p in plants])
        fixed = np.array([p.cost[2] for p in plants])
        needed = RESERVE * (self.load[:, 0].sum() + room)
        self.running = np.zeros(len(plants), bool)
        for plant in np.argsort(self._price + fixed / np.array([p.most for p in plants])):
            if self._most[self.running].sum() >= needed:
                break
            self.running[plant] = True
        self._fixed_cost = float(fixed[self.running].sum())
        rated = np.array([p.most for p in plants])
        self._shares = np.where(self.running, rated, 0) / rated[self.running].sum()

        # Flow in every line for one megawatt that each plant brings, or that the data center takes.
        # The first plant that runs balances both, so it cancels out.
        balance = np.zeros(len(plants))
        balance[int(np.argmax(self.running))] = 1
        takes = np.array(
            [self.network.sensitivity(b, [*balance, 0.0]) for b in range(len(config.buses))]
        )
        self._by_plant = -takes[[g.bus for g in config.generators]].T
        self._by_center = takes[bus]
        self._by_load = takes.T @ self.load[:, 0]
        # The plants that run share a sudden change among each other.
        self._relief = -(takes[bus] + self._by_plant @ self._shares)
        shares = [self.network.outage_shares(i) for i in range(len(config.branches))]
        self.failures = [i for i, share in enumerate(shares) if share]
        self._outage = np.array([shares[i] for i in self.failures]).T

        # The lowest voltage of every bus after each failure without a data center.
        self._weak: dict[int, Array] = {}
        without = self._solve(0.0, 0.0, _Limits())
        if without is None:
            raise ValueError("the network is overloaded without any data center")
        for k, failure in enumerate(self.fail_each(without), start=NOTHING):
            self._weak[k] = np.array(failure.at_first.voltage) - LITTLE_VOLTAGE

    def _solve(self, cut: float, megawatts: float | None, limits: _Limits) -> Schedule | None:
        """The linear model. Adds a failure only once it matters."""
        plants = len(self._most)
        demand = self.load[:, 0].sum() * (1 + LOSSES)
        rows: list[Array] = []
        bounds: list[float] = []

        def add(plant: Array, center: float, fixed: float, most: float) -> None:
            for sign in (1, -1):
                rows.append(np.append(sign * plant, sign * center))
                bounds.append(most - sign * fixed)

        for line, most in enumerate(self.limit):
            most *= limits.factor((line, NOTHING, False))
            add(self._by_plant[line], self._by_center[line], self._by_load[line], most)
        ends: list[tuple[float, float | None]] = [
            (least, most) if runs else (0.0, 0.0)
            for least, most, runs in zip(self._least, self._most, self.running, strict=True)
        ]
        ends.append((0.0, None) if megawatts is None else (megawatts, megawatts))
        # Cost only decides between equally large data centers.
        goal = np.append(self._price * (1e-4 if megawatts is None else 1), -1.0)
        balance = np.append(np.ones(plants), -1.0)
        known: set[tuple[int, int, bool]] = set()
        while True:
            found = linprog(
                goal,
                A_ub=np.array(rows),
                b_ub=np.array(bounds),
                A_eq=balance[None],
                b_eq=[demand],
                bounds=ends,
                method="highs",
            )
            if found.status != 0:
                return None
            given, center = found.x[:plants], float(found.x[plants])
            new = False
            for after_cut in (False, True) if cut else (False,):
                relief = cut * self._relief if after_cut else np.zeros(len(self.limit))
                by_center = self._by_center + relief
                flow = self._by_plant @ given + by_center * center + self._by_load
                failed = flow[:, None] + self._outage * flow[self.failures]
                highest = self.limit * (AT_FIRST if cut and not after_cut else 1)
                allowed_each = np.repeat(highest[:, None], len(self.failures), axis=1)
                for (line, k, when), factor in limits.factors.items():
                    if k != NOTHING and when == after_cut:
                        allowed_each[line, k] *= factor
                over = abs(failed) > allowed_each + 1e-3
                over[self.failures, np.arange(len(self.failures))] = False
                for line, k in zip(*np.nonzero(over), strict=True):
                    key = (int(line), int(k), after_cut)
                    allowed = allowed_each[line, k]
                    if key in known:
                        continue
                    known.add(key)
                    new = True
                    share, out = self._outage[line, k], self.failures[k]
                    add(
                        self._by_plant[line] + share * self._by_plant[out],
                        by_center[line] + share * by_center[out],
                        self._by_load[line] + share * self._by_load[out],
                        allowed,
                    )
            if not new:
                cost = float(self._price @ given) + self._fixed_cost
                return Schedule(given.tolist(), center, cut, cost)

    def draw(self, megawatts: float) -> None:
        """Lets the data center take this much."""
        real, reactive = self._own
        self.network.set_demand(self.bus, real + megawatts, reactive + REACTIVE * megawatts)

    def fail_each(self, schedule: Schedule) -> Iterator[Failure]:
        """What happens after every single failure, before and after the cut."""
        network: Network = self.network
        self.draw(schedule.megawatts)
        normal = network.flow([*schedule.generation, HOLDING])
        yield Failure(None, normal, normal)
        for branch in self.failures:
            network.set_in_service(branch, False)
            self.draw(schedule.megawatts)
            at_first = network.flow([*schedule.generation, HOLDING])
            self.draw(schedule.megawatts * (1 - schedule.cut))
            after_cut = network.flow([*schedule.generation, HOLDING])
            network.set_in_service(branch, True)
            yield Failure(branch, at_first, after_cut)

    def plan(self, cut: float = 0.0, megawatts: float | None = None) -> Schedule | None:
        """The cheapest generation for a data center of this size, or for the largest one possible.

        ``cut`` is the share of its power that it gives up within a minute if a line fails. None if
        there is no such generation.
        """
        best, voltage_holds = self._within_limits(cut, megawatts)
        if megawatts is not None:
            return best if voltage_holds else None
        if not voltage_holds:
            # Long lines lose their voltage before they reach their limit. The larger the data
            # center, the lower the voltage.
            widest = best or self._solve(cut, None, _Limits())
            best = None
            least, most = 0.0, widest.megawatts if widest else 0.0
            while most - least > CLOSEST_SIZE:
                size = (least + most) / 2
                schedule, voltage_holds = self._within_limits(cut, size)
                if voltage_holds:
                    best, least = schedule, size
                else:
                    most = size
        if best is None:
            return None
        # Each size gets its own generation, so a larger one may fit although this was the end.
        step = 0.1 * best.megawatts
        while step > CLOSEST_SIZE:
            schedule, voltage_holds = self._within_limits(cut, best.megawatts + step)
            if voltage_holds and schedule is not None:
                best = schedule
            else:
                step /= 2
        return best

    def _within_limits(self, cut: float, megawatts: float | None) -> tuple[Schedule | None, bool]:
        """A schedule in which no line carries too much, and whether the voltage holds as well."""
        limits = _Limits()
        for _ in range(12):
            schedule = self._solve(cut, megawatts, limits)
            if schedule is None:
                return None, False
            worst = [0.0, 0.0]
            lowest = 1.0
            fits = voltage_holds = True
            for k, failure in enumerate(self.fail_each(schedule), start=NOTHING):
                for after_cut, flow in ((False, failure.at_first), (True, failure.after_cut)):
                    if after_cut and (not cut or k == NOTHING):
                        continue
                    if not flow.solved:
                        voltage_holds = False
                        continue
                    waiting = bool(cut) and not after_cut and k != NOTHING
                    voltage = np.array(flow.voltage)
                    lowest = min(lowest, float(voltage.min()))
                    floor = LOWEST_AT_FIRST if waiting else LOWEST_VOLTAGE
                    voltage_holds &= bool((voltage >= np.minimum(floor, self._weak[k])).all())
                    loading = np.array(flow.mva) / self.limit
                    worst[after_cut] = max(worst[after_cut], float(loading.max()))
                    allowed = AT_FIRST if waiting else 1.0
                    for line in np.nonzero(loading > allowed)[0]:
                        key = (int(line), k, after_cut)
                        # The linear model knows only megawatts, and a line may carry much less of
                        # them than its limit because of reactive power.
                        real = abs(flow.megawatts[line]) / (allowed * self.limit[line])
                        limits.factors[key] = (
                            min(limits.factor(key), real) * (1 - ROOM) * allowed / loading[line]
                        )
                        fits = False
            if fits or not voltage_holds:
                found = Schedule(
                    schedule.generation,
                    schedule.megawatts,
                    cut,
                    schedule.cost,
                    worst[0],
                    worst[1] if cut else worst[0],
                    lowest,
                )
                return found, voltage_holds
        return None, False
