"""What the staff of a grid operator do: ask sites for less power, and read their reports.

It speaks plain OpenADR 3, so it is not limited to the practice server in ``grid_operator``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import aiohttp

from ebb.openadr import format_time

_REPORTS = [
    {"payloadType": "DEMAND", "readingType": "MEAN", "units": "KW"},
    {"payloadType": "DEMAND", "readingType": "PEAK", "units": "KW"},
    {"payloadType": "USAGE", "units": "KWH"},
]


class Desk:
    def __init__(self, session: aiohttp.ClientSession, url: str) -> None:
        self._session = session
        self._url = url.rstrip("/")
        self._headers: dict[str, str] = {}

    async def sign_in(self, client_id: str, client_secret: str) -> None:
        form = {
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
        }
        async with self._session.get(f"{self._url}/auth/server") as reply:
            reply.raise_for_status()
            address = (await reply.json())["tokenURL"]
        async with self._session.post(address, data=form) as reply:
            reply.raise_for_status()
            self._headers = {"Authorization": f"Bearer {(await reply.json())['access_token']}"}

    async def call(self, method: str, path: str, body: Any = None) -> Any:
        async with self._session.request(
            method, self._url + path, json=body, headers=self._headers
        ) as reply:
            if reply.status >= 400:
                raise ValueError(f"{method} {path}: {reply.status} {await reply.text()}")
            return await reply.json()

    async def ask(
        self,
        values: Sequence[float],
        seconds: float,
        start: float,
        kind: str = "IMPORT_CAPACITY_LIMIT",
        reports: Sequence[Mapping[str, Any]] = _REPORTS,
        **fields: Any,
    ) -> str:
        """Ask for a limit in kilowatts for each interval of so many seconds, and return its id."""
        programs = await self.call("GET", "/programs")
        if not programs:
            raise ValueError("the grid operator has no program yet")
        event = {
            "programID": programs[0]["id"],
            "payloadDescriptors": [
                {"objectType": "EVENT_PAYLOAD_DESCRIPTOR", "payloadType": kind, "units": "KW"}
            ],
            "reportDescriptors": list(reports),
            "intervalPeriod": {
                "start": format_time(start, "milliseconds"),
                "duration": f"PT{seconds:g}S",
            },
            "intervals": [
                {"id": number, "payloads": [{"type": kind, "values": [value]}]}
                for number, value in enumerate(values)
            ],
            **fields,
        }
        return str((await self.call("POST", "/events", event))["id"])
