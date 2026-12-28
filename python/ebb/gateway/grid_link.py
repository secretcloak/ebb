"""The link to the grid operator: fetches OpenADR 3 events, follows them and reports back.

In OpenADR's words this is a VEN, the side that is asked. The gateway asks the grid operator's
server for news every few seconds, so it works from behind a firewall. It remembers what it has
been told: if the connection fails during an event, the event goes on.
"""

from __future__ import annotations

import asyncio
import logging
import random
import secrets
import ssl
import time
from collections.abc import Mapping, Sequence
from dataclasses import astuple, dataclass
from typing import Any

import aiohttp

from ebb._engine import Phase
from ebb.gateway.config import GridConfig, require_encryption
from ebb.gateway.control import NotReady, Operator, PowerSummary
from ebb.gateway.servers import LiveFleet
from ebb.openadr import Limits, Order, format_time, parse_duration

log = logging.getLogger("ebb.gateway")

_FAILURES = (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError, TypeError)
_TIMEOUT = aiohttp.ClientTimeout(total=10)
_PAGE = 50  # The most that OpenADR allows.
_LONGEST = 24 * 3600.0
_CLOSE = 0.97  # A limit starts to matter when power comes this close to it.


@dataclass
class _Event:
    version: str
    limits: Limits
    source: tuple[dict[str, Any], float, float]  # What the limits were made from.
    reports: Sequence[Mapping[str, Any]] = ()
    usual: float | None = None  # Power before the event, for limits relative to it.
    followed: bool = False


class GridLink:
    def __init__(
        self,
        config: GridConfig,
        operator: Operator,
        session: aiohttp.ClientSession,
        fleet: LiveFleet | None = None,
        callback_token: str | None = None,
    ) -> None:
        self._fleet = fleet
        self._config = config
        self._operator = operator
        self._session = session
        self._ssl: ssl.SSLContext | bool = True
        if config.ca_file is not None:
            self._ssl = ssl.create_default_context(cafile=str(config.ca_file))
        self._events: dict[str, _Event] = {}
        self._refused: dict[str, str] = {}  # The version of events that made no sense.
        self._token: str | None = None
        self._token_ends = 0.0
        self._enrolled = False
        self._program: str | None = None
        self._last_contact: float | None = None
        self._applied: tuple[str, Order] | None = None
        self._look = asyncio.Event()
        self.callback_token = callback_token or secrets.token_urlsafe(32)

    @property
    def _leading(self) -> bool:
        return self._fleet is None or self._fleet.others.leading

    def look_now(self) -> None:
        self._look.set()

    # The copies of the gateway that do not lead know all of this too, so that they can take over.

    def memory(self) -> dict[str, Any]:
        return {
            "enrolled": self._enrolled,
            "program": self._program,
            "refused": self._refused,
            "last_contact": self._last_contact,
            "events": {
                name: [event.version, event.source, event.usual, event.followed]
                for name, event in self._events.items()
            },
            "applied": self._applied and [self._applied[0], *astuple(self._applied[1])],
        }

    def recall(self, memory: dict[str, Any]) -> None:
        self._enrolled = memory["enrolled"]
        self._program = memory["program"]
        self._refused = dict(memory["refused"])
        self._last_contact = memory["last_contact"]
        events = {}
        for name, (version, source, usual, followed) in memory["events"].items():
            known = self._events.get(name)
            same = known is not None and known.version == version
            limits = known.limits if known is not None and same else Limits(*source)
            reports = source[0].get("reportDescriptors") or ()
            events[name] = _Event(version, limits, tuple(source), reports, usual, followed)
        self._events = events
        applied = memory["applied"]
        self._applied = applied and (applied[0], Order(*applied[1:]))

    @property
    def oldest(self) -> float | None:
        """When the first event began that still has to be reported on."""
        return min((event.limits.start for event in self._events.values()), default=None)

    # Talking.

    async def _fetch_token(self) -> str:
        url = self._config.token_url
        if url is None:
            async with self._session.get(
                f"{self._config.url}/auth/server", timeout=_TIMEOUT, ssl=self._ssl
            ) as reply:
                reply.raise_for_status()
                url = str((await reply.json())["tokenURL"])
            require_encryption(url)
        form = {
            "grant_type": "client_credentials",
            "client_id": self._config.client_id,
            "client_secret": self._config.client_secret,
        }
        async with self._session.post(
            url, data=form, timeout=_TIMEOUT, allow_redirects=False, ssl=self._ssl
        ) as reply:
            reply.raise_for_status()
            found = await reply.json()
        self._token_ends = time.monotonic() + 0.9 * float(found.get("expires_in") or 3600)
        return str(found["access_token"])

    async def _call(
        self, method: str, path: str, query: Mapping[str, str] | None = None, body: Any = None
    ) -> Any:
        for attempt in (1, 2):
            if self._token is None or time.monotonic() > self._token_ends:
                self._token = await self._fetch_token()
            async with self._session.request(
                method,
                self._config.url + path,
                params=query,
                json=body,
                headers={"Authorization": f"Bearer {self._token}"},
                timeout=_TIMEOUT,
                ssl=self._ssl,
            ) as reply:
                if reply.status == 401 and attempt == 1:
                    self._token = None  # It may have been withdrawn.
                    continue
                reply.raise_for_status()
                return await reply.json()

    async def _all(self, path: str, query: Mapping[str, str]) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        while True:
            page = await self._call(
                "GET", path, {**query, "skip": str(len(found)), "limit": str(_PAGE)}
            )
            found += page
            if len(page) < _PAGE:
                return found

    async def _enrol(self) -> None:
        """Make this site known, find the program and ask for push messages."""
        site = self._config.site
        if not await self._call("GET", "/vens", {"venName": site}):
            await self._call(
                "POST", "/vens", body={"objectType": "VEN_VEN_REQUEST", "venName": site}
            )
        if self._config.program is not None:
            programs = await self._all("/programs", {})
            matching = [p["id"] for p in programs if p.get("programName") == self._config.program]
            if not matching:
                raise ValueError(f"the grid operator has no program {self._config.program!r}")
            self._program = matching[0]
        if self._config.callback_url is not None:
            subscription: dict[str, Any] = {
                "clientName": site,
                "objectOperations": [
                    {
                        "objects": ["EVENT"],
                        "operations": ["CREATE", "UPDATE", "DELETE"],
                        "callbackUrl": self._config.callback_url,
                        "bearerToken": self.callback_token,
                    }
                ],
            }
            if self._program is not None:
                subscription["programID"] = self._program
            await self._call("POST", "/subscriptions", body=subscription)
        self._enrolled = True
        log.info("linked to the grid operator as %s", site)

    async def _poll(self) -> None:
        if not self._enrolled:
            await self._enrol()
        query = {"active": "true"}
        if self._program is not None:
            query["programID"] = self._program
        found = {str(event["id"]): event for event in await self._all("/events", query)}
        now = self._operator.unix_time
        self._last_contact = now
        for name, event in found.items():
            version = str(event.get("modificationDateTime"))
            known = self._events.get(name)
            if (known and known.version == version) or self._refused.get(name) == version:
                continue
            try:
                spread = (event.get("intervalPeriod") or {}).get("randomizeStart") or "PT0S"
                most = abs(parse_duration(spread))
                source = (event, now, random.uniform(-most, most) if most else 0.0)
                limits = Limits(*source)
            except (ValueError, KeyError, TypeError, AttributeError) as error:
                # Better to miss one event, loudly, than to guess what it meant.
                log.error("grid event %s was refused: %s", name, error)
                self._refused[name] = version
                self._events.pop(name, None)
                continue
            log.info("grid event %s received", name)
            self._events[name] = _Event(
                version,
                limits,
                source,
                event.get("reportDescriptors") or (),
                known.usual if known else None,
                known.followed if known else False,
            )
        for name in set(self._events) - set(found):
            # The server stops listing an event once it is over. If that is too early, it was
            # cancelled.
            if self._events[name].limits.end > now:
                log.info("grid event %s was cancelled", name)
                del self._events[name]
        self._refused = {name: v for name, v in self._refused.items() if name in found}

    # Following.

    def _wanted(self, now: float) -> tuple[_Event, Order, float] | None:
        """The order that counts: of the most important event, and then the lowest one."""
        wanted = None
        for event in self._events.values():
            if (order := event.limits.at(now)) is None:
                continue
            if event.usual is None:
                try:
                    event.usual = self._operator.usual_watts
                except NotReady:
                    event.usual = self._operator.watts
            watts = order.watts(event.usual)
            key = (event.limits.priority, watts)
            if wanted is None or key < (wanted[0].limits.priority, wanted[2]):
                wanted = (event, order, watts)
        return wanted

    def follow(self) -> None:
        """Make the controller do what applies now."""
        now = self._operator.unix_time
        wanted = self._wanted(now)
        if wanted is None:
            if self._applied is not None:
                self._applied = None
                if self._operator.phase is Phase.EVENT:
                    self._operator.end_event()
            return
        event, order, watts = wanted
        event.followed = True
        applied = (event.limits.id + event.version, order)
        if applied == self._applied:
            return
        if self._applied is None and self._operator.watts < _CLOSE * watts:
            return  # The limit is there, but nothing has to change to stay below it.
        self._applied = applied
        self._operator.start_event(max(1.0, watts), event.limits.ends_after(now, _LONGEST))

    # Reporting.

    def _payloads(
        self, wanted: Sequence[Mapping[str, Any]], power: PowerSummary | None, hours: float
    ) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for descriptor in wanted:
            kind = descriptor["payloadType"]
            value: Any
            if kind == "OPERATING_STATE":
                value = "RUNNING_CURTAILED"
            elif power is None:
                continue
            elif kind == "USAGE":
                value = round(power.mean * power.covered * hours / 1e3, 3)
            elif descriptor.get("readingType") == "PEAK":
                value = round(power.peak / 1e3, 3)
            else:
                value = round(power.mean / 1e3, 3)
            found.append({"type": kind, "values": [value]})
        quality = "OK" if power and power.covered > 0.99 and self._metered else "ESTIMATED"
        found.append({"type": "DATA_QUALITY", "values": [quality if power else "MISSING"]})
        return found

    @property
    def _metered(self) -> bool:
        """Whether every working server has a meter."""
        return self._operator.metered >= self._operator.working > 0

    def _report(self, name: str, event: _Event) -> dict[str, Any] | None:
        """What the grid operator asked to know about an event that is over."""
        wanted = [
            descriptor
            for descriptor in event.reports
            if (descriptor.get("payloadType"), (descriptor.get("units") or "").upper())
            in {
                ("DEMAND", ""),
                ("DEMAND", "KW"),
                ("READING", "KW"),
                ("USAGE", ""),
                ("USAGE", "KWH"),
                ("OPERATING_STATE", ""),
            }
        ]
        if not wanted:
            return None
        described = []
        for descriptor in wanted:
            kind = descriptor["payloadType"]
            entry = {"objectType": "REPORT_PAYLOAD_DESCRIPTOR", "payloadType": kind}
            if kind == "USAGE":
                entry |= {"units": "KWH", "readingType": "SUMMED"}
            elif kind != "OPERATING_STATE":
                peak = descriptor.get("readingType") == "PEAK"
                entry |= {"units": "KW", "readingType": "PEAK" if peak else "MEAN"}
            described.append(entry)
        intervals = []
        for period in event.limits.periods:
            length = period.end - period.start
            if length <= 0:
                continue
            power = self._operator.log.between(period.start, period.end)
            intervals.append(
                {
                    "id": period.interval,
                    "intervalPeriod": {
                        "start": format_time(period.start),
                        "duration": f"PT{length:g}S",
                    },
                    "payloads": self._payloads(wanted, power, length / 3600),
                }
            )
        site = self._config.site
        return {
            "eventID": name,
            "clientName": site,
            "reportName": f"{site} during {name}"[:128],
            "payloadDescriptors": described,
            "resources": [{"resourceName": site, "intervals": intervals}],
        }

    async def _send_reports(self) -> None:
        now = self._operator.unix_time
        for name, event in list(self._events.items()):
            if event.limits.end + 1 > now:
                continue
            if event.followed and (report := self._report(name, event)) is not None:
                try:
                    await self._call("POST", "/reports", body=report)
                    log.info("reported on grid event %s", name)
                except aiohttp.ClientResponseError as error:
                    if error.status >= 500:
                        raise
                    log.error("the report on grid event %s was refused: %s", name, error)
            del self._events[name]

    # Both, for ever.

    async def _talk(self) -> None:
        while True:
            self._look.clear()
            if not self._leading:
                await asyncio.sleep(0.2)
                continue
            for step in (self._poll, self._send_reports):
                try:
                    await step()
                except _FAILURES as error:
                    log.warning("no contact with the grid operator: %r", error)
            wait = self._config.poll_seconds / self._operator.speed
            try:
                await asyncio.wait_for(self._look.wait(), wait * random.uniform(0.9, 1.1))
            except asyncio.TimeoutError:
                continue

    async def _act(self) -> None:
        while True:
            try:
                if self._leading:
                    self.follow()
            except Exception:
                log.exception("a grid event could not be followed")
            await asyncio.sleep(0.5 / self._operator.speed)

    async def run(self) -> None:
        await asyncio.gather(self._talk(), self._act())

    def status(self) -> dict[str, Any]:
        now = self._operator.unix_time
        contact = self._last_contact
        return {
            "enrolled": self._enrolled,
            "seconds_since_contact": None if contact is None else round(now - contact, 1),
            "events": [
                {
                    "id": name,
                    "starts": format_time(event.limits.start),
                    "ends": (
                        format_time(event.limits.end)
                        if event.limits.end < now + 365 * 86_400
                        else None
                    ),
                    "active": event.limits.at(now) is not None,
                }
                for name, event in self._events.items()
            ],
            "cutting": self._applied is not None,
        }
