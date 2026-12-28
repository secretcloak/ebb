"""One promise for several data centers together.

Each site alone has to leave a margin for its own bad hours. Their bad hours rarely come together,
so the margin of all of them can be smaller than the sum of the single ones. That is also why a
site that fails completely need not break the promise: the others can make up for it, if the promise
was made with that in mind.

The method is the one of ``ebb.promise``, for the sum of all sites. Failures are too rare to learn
from the past, so their probability has to be given. Every earlier window then counts several times:
with all sites, and without each of them, with the weight that this has.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

import numpy as np

from ebb.forecast import STEP, Series
from ebb.promise import HOUR, PromiseEngine

MOST_FAILURES = 2  # At the same time. More are counted as if every site had failed.


def weighted_limit(scores: Series, weights: Series, windows: int, confidence: float) -> float:
    """The lowest limit that covers this share of the weight, or infinity if there is none.

    The weights of one window add up to one. With only one score for each of the ``windows`` this is
    the limit of split conformal prediction: the next window counts as one that may be beyond all.
    """
    order = np.argsort(scores)
    covered = np.cumsum(weights[order]) / (windows + 1)
    enough = np.flatnonzero(covered >= confidence - 1e-9)
    return float(scores[order[enough[0]]]) if len(enough) else math.inf


@dataclass(frozen=True)
class Member:
    """A site of the pool.

    ``behind`` is how many seconds its clock is behind the clock of the pool. ``usual`` is the power
    that it needs without any cut in every step since ``usual_start``, by its own clock.
    """

    engine: PromiseEngine
    usual: Series
    usual_start: int
    behind: int = 0

    def held(self, start: int, seconds: int) -> Series:
        return self.engine.record(start - self.behind, seconds)

    def without_cut(self, start: int, seconds: int) -> Series:
        first = (start - self.behind - self.usual_start) // STEP
        return self.usual[first : first + seconds // STEP]


@dataclass(frozen=True)
class PoolPromise:
    """All sites together stay at or below ``watts`` from ``start`` for ``seconds``."""

    start: int
    seconds: int
    watts: float
    usual_watts: float
    confidence: float

    @property
    def cut(self) -> float:
        return self.usual_watts - self.watts


class Pool:
    """Makes promises for several sites, an hour ahead.

    ``failing`` is the probability that a site does not answer at all in an event, and just goes on.
    Sites fail independently of each other.

    With ``spare`` the promise does not weigh failures, but holds with any that many sites missing.
    Power networks are run by the same rule for one line.
    """

    def __init__(self, members: Sequence[Member], failing: float = 0.0, spare: int = 0) -> None:
        if not 0 <= failing < 1 or not 0 <= spare < len(members):
            raise ValueError("a pool needs sites that do not always fail")
        self.members = members
        self.failing = failing
        self.spare = spare
        self._scores: dict[tuple[int, int], tuple[list[float], list[float]]] = {}

    def failures(self) -> Iterator[tuple[tuple[int, ...], float]]:
        """The sites that may fail together, and the probability of just that."""
        count = len(self.members)
        for failed in range(min(MOST_FAILURES, count) + 1):
            each = self.failing**failed * (1 - self.failing) ** (count - failed)
            for sites in itertools.combinations(range(count), failed):
                yield sites, each

    def expect(self, now: int, seconds: int) -> tuple[Series, Series]:
        """Usual and lowest power of all sites together, as forecast at ``now``."""
        each = [m.engine.expect(now - m.behind, seconds // STEP) for m in self.members]
        return np.sum([e[0] for e in each], axis=0), np.sum([e[1] for e in each], axis=0)

    def level(self, start: int, seconds: int, failed: Sequence[int] = ()) -> float:
        """The lowest level that all sites could have held in a past window if some had failed."""
        together = sum(
            m.without_cut(start, seconds) if i in failed else m.held(start, seconds)
            for i, m in enumerate(self.members)
        )
        return float(np.max(together))

    def first_window(self) -> int:
        """The first full hour at which every site can make a forecast and has a record."""
        return max(m.engine.first_forecast() + m.behind for m in self.members)

    def _score(self, made_at: int, seconds: int) -> tuple[list[float], list[float]]:
        """Real level over forecast level with each possible failure, and how likely that is."""
        key = (made_at, seconds)
        if key not in self._scores:
            lowest = float(self.expect(made_at, seconds)[1].max())
            scores, weights = [], []
            if self.spare:
                missing = itertools.combinations(range(len(self.members)), self.spare)
                worst = max(self.level(made_at + HOUR, seconds, failed) for failed in missing)
                scores.append(worst / lowest)
                weights.append(1.0)
            for failed, weight in self.failures() if not self.spare else ():
                if weight > 0:
                    scores.append(self.level(made_at + HOUR, seconds, failed) / lowest)
                    weights.append(weight)
            if 1 - sum(weights) > 1e-12:
                scores.append(math.inf)
                weights.append(1 - sum(weights))
            self._scores[key] = scores, weights
        return self._scores[key]

    def promise(self, now: int, seconds: int, confidence: float = 0.95) -> PoolPromise | None:
        """The largest safe promise, or ``None`` if there is none."""
        scores: list[float] = []
        weights: list[float] = []
        windows = 0
        for made_at in range(self.first_window(), now - HOUR - seconds + 1, HOUR):
            more, their_weights = self._score(made_at, seconds)
            scores += more
            weights += their_weights
            windows += 1
        limit = weighted_limit(np.array(scores), np.array(weights), windows, confidence)
        if not math.isfinite(limit):
            return None
        usual, lowest = self.expect(now, seconds)
        promise = PoolPromise(
            start=now + HOUR,
            seconds=seconds,
            watts=float(lowest.max()) * limit,
            usual_watts=float(usual.mean()),
            confidence=confidence,
        )
        return promise if promise.cut > 0 else None
