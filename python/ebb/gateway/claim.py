"""The rules by which copies of the gateway agree on the one that steers.

All copies answer requests. Only one may put servers to sleep, slow GPUs down and talk to the grid
operator. That right comes from either of two places:

* A record in Kubernetes that names the copy. It has to be renewed all the time, and another copy
  may take it once it has not changed for a while.
* The other copies. Each of them promises, again and again, not to take over for a while. This is
  why steering goes on when Kubernetes itself does not answer.

The one that steers always gives up its right a little sooner than the others may take it. Copies
measure time only against their own clocks, so the clocks need not agree on what time it is.

Every copy that takes over gets a higher number, the term. Whoever has seen a term ignores all lower
ones, so a copy that was cut off or frozen for a while cannot disturb its successor.

`models/Steering.tla` describes these rules in a form in which a program has tried every order of
events. That is where the less obvious ones come from.
"""

from __future__ import annotations

import math
from collections.abc import Iterable

# The one that steers trusts its right for this share of the time that others wait.
_CAUTION = 0.8


class Claim:
    """What one copy knows about who steers. All moments are readings of its own clock."""

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds
        self.term = 0  # The highest one seen.
        self.leading = False
        # While it steers.
        self._until = -math.inf
        self._awake_until = -math.inf
        self._promises: dict[str, float] = {}
        # While it does not.
        self._seen: str | None = None
        self._unchanged_since = math.inf
        self._promised_until = -math.inf
        self._silent: dict[str, tuple[float, float]] = {}  # The others that do not answer.

    # For the copy that steers.

    def win(self, term: int, asked: float, now: float) -> bool:
        """The record names this copy now. It was asked for at the moment ``asked``.

        If the answer took too long, somebody else may have the record by now.
        """
        if now >= asked + _CAUTION * self.seconds:
            return False
        self.term = term
        self.leading = True
        self._promises = {}
        self.renew(asked)
        self._awake_until = now + _CAUTION * self.seconds
        return True

    def renew(self, asked: float) -> None:
        self._until = asked + _CAUTION * self.seconds

    def still_leads(self, now: float) -> bool:
        """To be called all the time. Finds out whether this copy was frozen for too long.

        Then others may have asked it whether it steers, and taken over when no answer came.
        """
        if self.leading and now >= max(self._until, self._awake_until):
            self.lose()
        if self.leading:
            self._awake_until = now + _CAUTION * self.seconds
        return self.leading

    def trust(self, name: str, asked: float) -> None:
        """Another copy has promised to keep still, in answer to a question sent at ``asked``."""
        self._promises[name] = asked + _CAUTION * self.seconds

    def lose(self, term: int = 0) -> None:
        self.leading = False
        self.term = max(self.term, term)
        self._seen = None
        self._silent = {}

    def may_steer(self, now: float, others: Iterable[str]) -> bool:
        """Whether nobody else can have taken over yet. ``others`` are the copies that exist."""
        if not self.leading:
            return False
        if now < self._until:
            return True
        promised = all(self._promises.get(name, -math.inf) > now for name in others)
        return promised and now < self._awake_until

    # For all others.

    def see(self, version: str, now: float) -> None:
        """The record is at this version."""
        if version != self._seen:
            self._seen = version
            self._unchanged_since = now

    def promise(self, term: int, now: float) -> bool:
        """Keep still for a while, unless the one that asks has been replaced."""
        if term < self.term or (self.leading and term == self.term):
            return False
        if self.leading:
            self.lose()
        self.term = term
        self._promised_until = now + self.seconds
        return True

    def bound(self, now: float) -> bool:
        """Whether this copy knows of one that steers."""
        return self.leading or now < self._promised_until

    def answered(self, name: str) -> None:
        """Another copy has said whether it knows of one that steers."""
        self._silent.pop(name, None)

    def unanswered(self, name: str, asked: float, now: float) -> None:
        """Another copy has said nothing between these two moments."""
        since, until = self._silent.get(name, (asked, asked))
        gap = self.seconds / 2
        if asked - until > gap or now - asked > gap:
            since = asked = now  # This copy may have been frozen, and could not listen.
        self._silent[name] = (since, now)

    def is_silent(self, name: str) -> bool:
        """Whether the other copy has not answered for so long that it cannot be steering."""
        since, until = self._silent.get(name, (0.0, 0.0))
        return until - since >= self.seconds

    def may_take(self, now: float, others: Iterable[str]) -> bool:
        """Whether nobody can be steering. ``others`` are the copies that do not answer."""
        if self.bound(now) or now < self._unchanged_since + self.seconds:
            return False
        return all(self.is_silent(name) for name in others)
