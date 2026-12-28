"""The gateway's side of Ebb's agent, the small program on every machine with GPUs."""

from __future__ import annotations

import asyncio
import logging
import math
import time
from typing import TYPE_CHECKING, Any

import aiohttp

if TYPE_CHECKING:
    from ebb.gateway.servers import LiveServer

log = logging.getLogger("ebb.gateway")

_FAILURES = (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError, TypeError)
_ASK = aiohttp.ClientTimeout(total=0.8)  # The controller waits for this once a second.
_SET = aiohttp.ClientTimeout(total=2)
_REPEAT = 15.0  # An agent gives up a slow clock when it has heard nothing for a minute.


class Agent:
    """Reads the power of one machine and sets the clocks of its GPUs."""

    def __init__(self, url: str, session: aiohttp.ClientSession, key: str | None = None) -> None:
        self.url = url
        self.servers: set[LiveServer] = set()  # The AI servers on this machine.
        self.clock = math.nan  # What the agent last said, or NaN if that is not known.
        self.watts: float | None = None  # Since the last reading, or None if it is unknown.
        self.cap = math.nan  # What it last said that each GPU may draw, in watts.
        self._session = session
        self._headers = {"Authorization": f"Bearer {key}"} if key else {}
        self._last: tuple[float, float] | None = None
        self._stuck = False
        self._said = -math.inf
        self._works = True

    def _note(self, error: BaseException | None) -> None:
        if (error is None) != self._works:
            self._works = error is None
            if error is None:
                log.info("the agent %s works again", self.url)
            else:
                log.warning("the agent %s does not work: %r", self.url, error)

    async def read(self) -> None:
        """Find out how much power the machine has used since the last call."""
        self.watts = None
        try:
            async with self._session.get(
                f"{self.url}/power", headers=self._headers, timeout=_ASK
            ) as reply:
                reply.raise_for_status()
                found: dict[str, Any] = await reply.json()
            seconds, joules = float(found["seconds"]), float(found["joules"])
            self.clock = float(found["clock"])
            self.cap = float(found.get("limit", math.nan))
        except _FAILURES as error:
            self.clock = self.cap = math.nan
            self._note(error)
            return
        self._note(None)
        last, self._last = self._last, (seconds, joules)
        # The counters begin again if the agent does. One that does not move is stuck, because even
        # an idle machine uses power. Taking it at its word would look like a cut. When it moves
        # again, it jumps, so the step after that is the first to believe.
        was_stuck, self._stuck = self._stuck, last is not None and joules == last[1]
        if last is None or was_stuck or self._stuck:
            return
        if seconds > last[0] and joules > last[1]:
            self.watts = (joules - last[1]) / (seconds - last[0])

    async def obey(self, term: int = 0) -> bool:
        """Set the clock that the servers on this machine should have, if it has another.

        An agent refuses a lower ``term`` than it has seen, so a copy of the gateway that has been
        replaced cannot set any clocks. It learns so from the answer, which is False.
        """
        if not self.servers:
            return True
        # A server that needs its speed is not slowed down for another one on the same machine.
        clock = max(server.duty.clock for server in self.servers)
        again = clock < 1 and time.monotonic() - self._said > _REPEAT
        if abs(clock - self.clock) < 1e-6 and not again:
            return True
        return await self._set({"share": clock, "term": term})

    async def limit(self, cap: float, usual: float, term: int = 0) -> bool:
        """Let no GPU of this machine draw more than ``cap`` watts. Its clock is left alone.

        The answer means the same as that of `obey`.
        """
        again = cap < usual and time.monotonic() - self._said > _REPEAT
        if abs(cap - self.cap) < 0.5 and not again:
            return True
        return await self._set({"share": 1, "watts": cap, "term": term})

    async def _set(self, order: dict[str, float]) -> bool:
        try:
            async with self._session.post(
                f"{self.url}/clock",
                json=order,
                headers=self._headers,
                timeout=_SET,
            ) as reply:
                if reply.status == 409:
                    return False
                reply.raise_for_status()
        except _FAILURES as error:
            # The server itself may well work. Without the agent it just stays as fast as it is.
            self._note(error)
            return True
        self.clock = order["share"]
        self.cap = order.get("watts", 0.0)
        self._said = time.monotonic()
        return True
