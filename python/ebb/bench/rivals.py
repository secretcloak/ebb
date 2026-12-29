"""Other people's ideas, rebuilt for the benchmark from what they have published.

None of this is their code. docs/rivals.md says what was kept, what had to be adapted, and what is
missing. All of them get two things here that their papers do not describe: they steer by the meter
of the whole site, with cooling, and they stay below the highest power from before the event until
nothing is held back any more. Without those, most of them would fail for reasons that have
nothing to do with their ideas.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from ebb._engine import Demand, Hardware, SiteConfig, TrainingHardware
from ebb.bench.protocol import PRIORITIES, Json

Step = Callable[[Json], Json]

MARGIN = 0.99  # Steer this far below the limit, because the average of five minutes counts.
HISTORY = 300  # Seconds of traffic that a controller looks back.
NORMAL: Json = {"pooled": False, "urgent_clock": 1.0, "flexible_per_second": -1.0}


class Meter:
    """What all of them need: the limit of the moment, and the traffic of the last minutes."""

    def __init__(self, servers: int) -> None:
        self.servers = servers
        self.limit: float | None = None  # None: nothing to do.
        self.event = False
        self._minute: deque[float] = deque(maxlen=60)
        self._highest = 0.0
        self._totals: deque[Json] = deque(maxlen=HISTORY + 1)

    def see(self, seen: Json, busy: bool) -> bool:
        """Takes in one second. ``busy``: something is still held back.

        True if servers have to be divided anew: an event starts, or some of them broke.
        """
        self._totals.append(seen["serving"]["totals"])
        self._minute.append(seen["watts"])
        before = self.event
        self.event = seen["event"] is not None
        if self.event:
            self.limit = MARGIN * seen["event"]["watts"]
        elif before or (self.limit is not None and busy):
            self.limit = self._highest
        else:
            self.limit = None
            if len(self._minute) == 60:
                self._highest = max(self._highest, sum(self._minute) / 60)
        broken = seen["serving"]["working"] != self.servers
        self.servers = seen["serving"]["working"]
        return (self.event and not before) or (self.limit is not None and broken)

    def demand(self) -> list[Demand]:
        """Requests and tokens per second of each priority."""
        first, last = self._totals[0], self._totals[-1]
        seconds = max(1, len(self._totals) - 1)
        out = []
        for name in PRIORITIES:
            requests, prompts, finished, tokens = (
                last[name][key] - first[name][key]
                for key in ("requests", "prompt_tokens", "finished", "finished_answer_tokens")
            )
            rate = requests / seconds
            out.append(Demand(rate, prompts / seconds, rate * tokens / max(1, finished)))
        return out


def split(demand: Sequence[Demand], servers: int) -> list[int]:
    """A pool for each priority, all equally busy."""
    work = [d.answer_tokens * 0.0168 / 60 + d.prompt_tokens * 5e-5 for d in demand]
    total = sum(work) or 1.0
    pools = [max(1, round(servers * w / total)) for w in work]
    pools[0] += servers - sum(pools)
    return pools


def _share(all_of: Demand, part: float) -> Demand:
    return Demand(part * all_of.requests, part * all_of.prompt_tokens, part * all_of.answer_tokens)


def cap_for_speed(hardware: TrainingHardware, speed: float) -> float:
    """The power limit at which a GPU trains at this share of its full speed."""
    low, high = hardware.lowest_cap, hardware.full_cap
    if hardware.speed(low) >= speed:
        return low
    for _ in range(30):
        middle = (low + high) / 2
        low, high = (low, middle) if hardware.speed(middle) >= speed else (middle, high)
    return high


class Throttle:
    """One number from 0 (normal) to 1 (the most a method can do), steered by the meter."""

    def __init__(self, watts: float) -> None:
        self._watts = watts  # What it saves from 0 to 1, roughly.
        self.at = 0.0

    def steer(self, over: float) -> float:
        # Quickly down, slowly up: cooling follows the machines by minutes.
        gain = 0.25 if over > 0 else 0.02
        self.at = min(1.0, max(0.0, self.at + gain * over / self._watts))
        return self.at


def uniform(site: SiteConfig) -> Step:
    """Every GPU gets the same share of its speed taken away, whatever it does."""
    meter = Meter(site.fleet.servers)
    hardware = site.fleet.hardware
    saves = site.fleet.servers * 0.6 * hardware.answering_low_watts
    for job in site.training:
        full, least = job.hardware.full_cap, job.hardware.lowest_cap
        saves += job.servers * job.hardware.gpus * (full - least)
    throttle = Throttle(saves)

    def step(seen: Json) -> Json:
        meter.see(seen, throttle.at > 0)
        if meter.limit is None:
            return {}
        x = throttle.steer(seen["watts"] - meter.limit)
        return {
            "serving": {"urgent_clock": 1 - x * (1 - hardware.lowest_clock)},
            "training": [
                {"cap": j.hardware.full_cap - x * (j.hardware.full_cap - j.hardware.lowest_cap)}
                for j in site.training
            ],
        }

    return step


# The clocks of POLCA, as shares of the 1,410 MHz that an A100 reaches.
_LOW_FIRST, _LOW_SECOND, _HIGH, _BRAKE = 1275 / 1410, 1110 / 1410, 1305 / 1410, 288 / 1410
_GRACE = 20  # Seconds above the limit before the brake.
_BRAKE_SECONDS = 40


def polca(site: SiteConfig) -> Step:
    """Thresholds at 80% and 89% of the limit, and a brake above it (Microsoft, 2024).

    Urgent requests have the high priority. Everything else has the low one.
    """
    meter = Meter(site.fleet.servers)
    lowest = site.fleet.hardware.lowest_clock
    first = second = high = False
    pools: list[int] = []
    above = 0  # Seconds above the limit.
    brake = 0  # Seconds until the brake is released.

    def step(seen: Json) -> Json:
        nonlocal first, second, high, pools, above, brake
        if meter.see(seen, first or second):
            pools = split(meter.demand(), meter.servers)
        if meter.limit is None:
            if not pools:
                return {}
            pools = []
            jobs = [{"cap": job.hardware.full_cap} for job in site.training]
            return {"serving": NORMAL, "training": jobs}
        power = seen["watts"] / meter.limit
        # Algorithm 1 of the paper, once in a second. The brake waits until the clocks had time.
        brake = max(0, brake - 1)
        above = above + 1 if power > 1 else 0
        if above > _GRACE:
            brake = _BRAKE_SECONDS
        if power > 0.89:
            high = second
            second = True
        elif power > 0.80:
            first = True
        if second and power < 0.84 and not brake:
            second = high = False
            first = True
        if first and not second and power < 0.75:
            first = False
        slow = _BRAKE if brake else _LOW_SECOND if second else _LOW_FIRST if first else 1.0
        fast = _BRAKE if brake else _HIGH if high else 1.0
        slow, fast = max(lowest, slow), max(lowest, fast)
        return {
            "serving": {
                "pooled": True,
                "urgent_servers": pools[0],
                "standard_servers": pools[1],
                "flexible_servers": pools[2],
                "urgent_clock": fast,
                "standard_clock": slow,
                "flexible_clock": slow,
            },
            "training": [{"cap": cap_for_speed(j.hardware, slow)} for j in site.training],
        }

    return step


# How much throughput a tier may lose on average over three hours.
_TIERS = {"standard": 0.10, "flexible": 0.50}
_JOB_TIERS = (0.25, 0.50)
_HOURS = 3


def tiers(site: SiteConfig) -> Step:
    """Every job has a tier, and gives up the same share of what its tier allows (Emerald AI, 2025).

    Urgent requests are never touched. This is "DVFS + job pausing, fair", which its authors found
    to be the best compromise.
    """
    meter = Meter(site.fleet.servers)
    hardware = site.fleet.hardware
    saves = 0.3 * site.fleet.servers * hardware.answering_low_watts
    for job in site.training:
        saves += job.servers * (job.hardware.training_watts - job.hardware.holding_watts)
    throttle = Throttle(saves)
    pools: list[int] = []
    arrivals = 0.0
    paused = [False] * len(site.training)

    def allowed(tier: float) -> float:
        return min(1.0, _HOURS * tier)  # The whole loss may fall into this one hour.

    def step(seen: Json) -> Json:
        nonlocal pools, arrivals
        held = seen["serving"]["held"] > 0
        if meter.see(seen, throttle.at > 0 or held):
            demand = meter.demand()
            pools, arrivals = split(demand, meter.servers), demand[2].requests
        if meter.limit is None:
            if not pools:
                return {}
            pools = []
            return {"serving": NORMAL}
        x = throttle.steer(seen["watts"] - meter.limit)
        jobs = []
        for i, job in enumerate(site.training):
            loss = x * allowed(_JOB_TIERS[i % 2])
            # A job that would have to be slower than its GPUs can go has to pause.
            slowest = job.hardware.speed(job.hardware.lowest_cap)
            paused[i] = 1 - loss < slowest * (1.2 if paused[i] else 1.0)
            jobs.append({"cap": cap_for_speed(job.hardware, 1 - loss), "pause": paused[i]})
        flexible = 1 - x * allowed(_TIERS["flexible"])
        working = max(1, round(pools[2] * flexible)) if flexible > 0 else 0
        return {
            "serving": {
                "pooled": True,
                "urgent_servers": pools[0],
                "standard_servers": pools[1],
                "flexible_servers": working,
                "sleeping_servers": pools[2] - working,
                "standard_clock": max(hardware.lowest_clock, 1 - x * allowed(_TIERS["standard"])),
                "flexible_per_second": (1.2 if held and x < 1 else 1.0) * arrivals * flexible,
            },
            "training": jobs,
        }

    return step


@dataclass
class Stage:
    """A pool of PowerSlider: how many servers it has, how fast they are, and what it may lose."""

    demand: Demand
    weight: float
    bound: float  # How many times slower its answers may become.
    servers: int
    clock: float = 1.0


def _busy(hardware: Hardware, demand: Demand, servers: int, clock: float) -> tuple[float, float]:
    """Watts of a pool, and the seconds that a token takes. Infinite if it cannot keep up."""
    if servers < 1:
        return 0.0, 0.0 if demand.requests <= 0 else float("inf")
    reading = hardware.seconds_per_prompt_token * demand.prompt_tokens / servers / clock
    if reading >= 0.95:
        return servers * hardware.prompt_reading_watts(clock), float("inf")
    running = 0.0
    for _ in range(30):
        seconds = hardware.round_seconds + hardware.seconds_per_running * running
        crowded = min(1.0, running / hardware.compute_bound_running)
        needed = hardware.free_clock + (1 - hardware.free_clock) * crowded
        round_ = seconds * max(1.0, needed / clock) / (1 - reading)
        now = demand.answer_tokens / servers * round_
        if now > 400:
            return servers * hardware.answering_watts(400, clock), float("inf")
        if abs(now - running) < 0.01:
            break
        running = now
    watts = reading * hardware.prompt_reading_watts(clock)
    watts += (1 - reading) * hardware.answering_watts(running, clock)
    return servers * watts, round_


_CLOCK_STEP = 0.05
_ROOM = 0.985  # The solver aims this far below, so that the backstop is for what it got wrong.
_EPOCH = 300  # Seconds between changes of the pools,
_REFINE = 10  # and between changes of the clocks.


def powerslider(site: SiteConfig) -> Step:
    """Takes each watt from where it hurts least (PowerSlider, 2026).

    Clocks go down step by step, always where the impact for each watt is smallest. Classes are
    urgent (latency critical), standard (a contract that allows some delay) and flexible requests
    and training (best effort). If the slowest clocks are not enough, it empties servers and
    switches them off, best effort first. Between solutions, a cap on every GPU holds the limit.
    """
    meter = Meter(site.fleet.servers)
    hardware = site.fleet.hardware
    stages: list[Stage] = []
    caps = [job.hardware.full_cap for job in site.training]
    pause = [False] * len(site.training)
    listens = [True] * len(site.training)
    usual = [0.0, 0.0, 0.0]
    since = 0
    bias = 0.0  # What the model has got wrong, by the meter.
    emergency = 1.0  # The backstop: 1 is off, and 0 is the most that it does.
    admitted = 1.0

    def job_watts(i: int) -> float:
        job = site.training[i]
        if pause[i]:
            return float(job.servers * job.hardware.holding_watts)
        return job.servers * job.hardware.watts(caps[i])

    def model() -> float:
        serving = sum(_busy(hardware, s.demand, s.servers, s.clock)[0] for s in stages)
        off = meter.servers - sum(s.servers for s in stages)
        return serving + off * hardware.sleeping_watts + sum(map(job_watts, range(len(caps))))

    def impact(p: int, stage: Stage, clock: float) -> float:
        seconds = _busy(hardware, stage.demand, stage.servers, clock)[1]
        return seconds / usual[p]

    def solve(budget: float) -> None:
        nonlocal admitted
        for stage in stages:
            stage.clock = 1.0
        for i, job in enumerate(site.training):
            caps[i], pause[i] = job.hardware.full_cap, False
        watts = model()
        while watts > budget:
            # The next step down of every pool and job: impact for each watt.
            best: tuple[float, Callable[[], None], float] | None = None
            for p, stage in enumerate(stages):
                clock = stage.clock - _CLOCK_STEP
                if clock < hardware.lowest_clock - 1e-9:
                    continue
                if (slower := impact(p, stage, clock)) > stage.bound:
                    continue
                saved = _busy(hardware, stage.demand, stage.servers, stage.clock)[0]
                saved -= _busy(hardware, stage.demand, stage.servers, clock)[0]
                hurt = stage.weight * (slower - impact(p, stage, stage.clock)) * stage.servers
                rank = (hurt + 1e-6) / max(saved, 1e-3)

                def slow(stage: Stage = stage, clock: float = clock) -> None:
                    stage.clock = clock

                if saved > 0 and (best is None or rank < best[0]):
                    best = rank, slow, saved
            for i, job in enumerate(site.training):
                cap = caps[i] - 25
                if cap < job.hardware.lowest_cap or not listens[i]:
                    continue
                saved = job.servers * (job.hardware.watts(caps[i]) - job.hardware.watts(cap))
                lost = job.hardware.speed(caps[i]) - job.hardware.speed(cap)
                rank = lost * job.servers * job.hardware.gpus / hardware.gpus / saved

                def lower(i: int = i, cap: float = cap) -> None:
                    caps[i] = cap

                if best is None or rank < best[0]:
                    best = rank, lower, saved
            if best is None:
                break
            best[1]()
            watts -= best[2]
        # Too deep for clocks alone. First move the work to fewer servers, best effort first,
        # as long as every class stays within its bound, and switch the others off.
        for p in (2, 1, 0):
            stage = stages[p]
            before, _ = _busy(hardware, stage.demand, stage.servers, stage.clock)
            while watts > budget and stage.servers > 2:
                after, seconds = _busy(hardware, stage.demand, stage.servers - 1, stage.clock)
                if seconds / usual[p] > stage.bound:
                    break
                stage.servers -= 1
                watts -= before - after - hardware.sleeping_watts
                before = after
        # Then best effort has to stop.
        for i in reversed(range(len(caps))):
            if watts > budget and listens[i]:
                before = job_watts(i)
                pause[i] = True
                watts -= before - job_watts(i)
        admitted = 1.0
        best_effort, full, enough = stages[2], stages[2].demand, stages[2].servers
        while watts > budget and best_effort.servers > 0:
            before, _ = _busy(hardware, best_effort.demand, best_effort.servers, best_effort.clock)
            fewer = min(best_effort.servers, max(1, enough // 10))
            best_effort.servers -= fewer
            admitted = best_effort.servers / enough
            best_effort.demand = _share(full, admitted)
            after, _ = _busy(hardware, best_effort.demand, best_effort.servers, best_effort.clock)
            watts -= before - after - fewer * hardware.sleeping_watts

    pools: list[int] = []

    def step(seen: Json) -> Json:
        nonlocal pools, since, bias, emergency
        listens[:] = [job["listens"] for job in seen["training"]]
        held = seen["serving"]["held"] > 0
        slowed = held or emergency < 1 or any(pause) or any(s.clock < 1 for s in stages)
        slowed = slowed or any(
            c < j.hardware.full_cap for c, j in zip(caps, site.training, strict=True)
        )
        anew = meter.see(seen, slowed)
        if meter.limit is None:
            if not stages:
                return {}
            stages.clear()
            jobs = [{"cap": job.hardware.full_cap, "pause": False} for job in site.training]
            return {"serving": NORMAL, "training": jobs}
        over = seen["watts"] - meter.limit
        since += 1
        if anew or since % _EPOCH == 0:
            demand = meter.demand()
            pools = split(demand, meter.servers)
            limits = ((100.0, 1.1), (10.0, 1.4), (1.0, 20.0))
            stages[:] = [
                Stage(d, weight, bound, n)
                for d, (weight, bound), n in zip(demand, limits, pools, strict=True)
            ]
            usual[:] = [_busy(hardware, s.demand, s.servers, 1.0)[1] for s in stages]
        if anew:
            since, bias = 0, 0.0
        machines = seen["watts"] - seen["building"]["losses"] - seen["building"]["cooling"]
        if anew or since % _REFINE == 0:
            if not anew:
                bias = 0.5 * bias + 0.5 * (machines - model())
            for p, stage in enumerate(stages):
                stage.demand = meter.demand()[p]
                stage.servers = pools[p]
            solve(_ROOM * meter.limit - (seen["watts"] - machines) - bias)
        # The backstop hits best effort first, and the contract only if that is not enough.
        emergency = min(1.0, max(0.0, emergency - (0.05 if over > 0 else -0.02)))
        low, contract = max(0.4, emergency), min(1.0, 0.8 + emergency / 2)
        arrivals = meter.demand()[2].requests
        lowest = hardware.lowest_clock
        return {
            "serving": {
                "pooled": True,
                "urgent_servers": stages[0].servers,
                "standard_servers": stages[1].servers,
                "flexible_servers": stages[2].servers,
                "sleeping_servers": meter.servers - sum(s.servers for s in stages),
                "urgent_clock": stages[0].clock,
                "standard_clock": max(lowest, stages[1].clock * contract),
                "flexible_clock": max(lowest, stages[2].clock * low),
                "draining_clock": lowest,
                "flexible_per_second": arrivals * admitted * (1.2 if held and admitted == 1 else 1),
            },
            "training": [
                {"cap": max(j.hardware.lowest_cap, cap * low), "pause": paused}
                for j, cap, paused in zip(site.training, caps, pause, strict=True)
            ],
        }

    return step


RIVALS: dict[str, Callable[[SiteConfig], Step]] = {
    "uniform": uniform,
    "polca": polca,
    "tiers": tiers,
    "powerslider": powerslider,
}
