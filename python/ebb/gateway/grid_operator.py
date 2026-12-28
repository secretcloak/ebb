"""A small grid operator to practise with: the other side of the OpenADR 3 link.

In OpenADR's words this is a VTN. It keeps everything in memory and has two clients, one for the
grid operator's own staff and one for the sites. A real grid operator runs its own server.
"""

from __future__ import annotations

import asyncio
import hmac
import itertools
import logging
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import parse_qs

import aiohttp
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from ebb.openadr import format_time, parse_duration, parse_time, periods

log = logging.getLogger("ebb.grid")

STAFF = "grid-staff"
SITE = "site"
_KINDS = {
    "programs": ("PROGRAM", "programName"),
    "events": ("EVENT", "programID"),
    "reports": ("REPORT", "eventID"),
    "subscriptions": ("SUBSCRIPTION", "clientName"),
    "vens": ("VEN", "venName"),
}
# What a site may write. Staff may write everything else.
_FROM_SITES = {"reports", "subscriptions", "vens"}
_TOKEN_SECONDS = 3600


class Problem(Exception):
    def __init__(self, status: int, title: str) -> None:
        super().__init__(title)
        self.status = status


def _over(event: dict[str, Any], now: float) -> bool:
    if not event.get("intervals"):
        return False
    try:
        found = periods(event, parse_time(event["createdDateTime"]))
    except (ValueError, KeyError, TypeError):
        return False
    end = found[-1].end
    if event.get("duration"):
        end = max(end, found[0].start + parse_duration(event["duration"]))
    return end <= now


def create_app(staff_secret: str, site_secret: str, program: str = "Peak relief") -> FastAPI:
    clients = {STAFF: staff_secret, SITE: site_secret}
    tokens: dict[str, tuple[str, float]] = {}
    store: dict[str, dict[str, dict[str, Any]]] = {kind: {} for kind in _KINDS}
    numbers = itertools.count(1)
    pushing: set[asyncio.Task[None]] = set()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            app.state.session = session
            yield

    app = FastAPI(title="Ebb practice grid operator", lifespan=lifespan)
    app.state.store = store
    app.state.tokens = tokens
    now = format_time(time.time())
    store["programs"]["program-0"] = {
        "id": "program-0",
        "programName": program,
        "createdDateTime": now,
        "modificationDateTime": now,
        "objectType": "PROGRAM",
    }

    @app.exception_handler(Problem)
    async def explain(_: Request, problem: Problem) -> Response:
        body = {"title": str(problem), "status": problem.status}
        return JSONResponse(body, problem.status, media_type="application/problem+json")

    def who(request: Request) -> str:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        client, ends = tokens.get(token.strip(), ("", 0.0))
        if scheme.lower() != "bearer" or time.monotonic() > ends:
            raise Problem(401, "no valid token")
        return client

    def collection(kind: str) -> dict[str, dict[str, Any]]:
        if kind not in _KINDS:
            raise Problem(404, "there is nothing here")
        return store[kind]

    def may_write(client: str, kind: str) -> None:
        if (client == SITE) != (kind in _FROM_SITES):
            raise Problem(403, f"{client} may not change {kind}")

    async def body_of(request: Request, kind: str) -> dict[str, Any]:
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict) or not body.get(_KINDS[kind][1]):
            raise Problem(400, f"{_KINDS[kind][1]} is missing")
        if kind == "events" and body["programID"] not in store["programs"]:
            raise Problem(400, "there is no such program")
        if kind == "reports" and body["eventID"] not in store["events"]:
            raise Problem(400, "there is no such event")
        return body

    async def push(request: Request, kind: str, operation: str, item: dict[str, Any]) -> None:
        session: aiohttp.ClientSession = request.app.state.session
        for subscription in list(store["subscriptions"].values()):
            if subscription.get("programID") not in (None, item.get("programID")):
                continue
            for wish in subscription["objectOperations"]:
                if _KINDS[kind][0] not in wish["objects"] or operation not in wish["operations"]:
                    continue
                message = {"objectType": _KINDS[kind][0], "operation": operation, "object": item}
                headers = {"Authorization": f"Bearer {wish.get('bearerToken')}"}
                try:
                    async with session.post(
                        wish["callbackUrl"], json=message, headers=headers, allow_redirects=False
                    ) as reply:
                        reply.raise_for_status()
                except (aiohttp.ClientError, asyncio.TimeoutError) as error:
                    log.warning("could not reach %s: %r", wish["callbackUrl"], error)

    def announce(request: Request, kind: str, operation: str, item: dict[str, Any]) -> None:
        task = asyncio.create_task(push(request, kind, operation, item))
        pushing.add(task)
        task.add_done_callback(pushing.discard)

    async def verify(request: Request, subscription: dict[str, Any]) -> None:
        """An address counts only if it repeats a random word, as the standard demands."""
        session: aiohttp.ClientSession = request.app.state.session
        for wish in subscription.get("objectOperations") or ():
            word = secrets.token_urlsafe(16)
            try:
                async with session.get(
                    wish["callbackUrl"], params={"echo": word}, allow_redirects=False
                ) as reply:
                    if reply.status == 200 and word in await reply.text():
                        continue
            except (aiohttp.ClientError, asyncio.TimeoutError):
                pass
            raise Problem(400, "the callback address does not answer as it should")

    @app.get("/auth/server")
    async def server(request: Request) -> dict[str, str]:
        return {"tokenURL": f"{str(request.base_url).rstrip('/')}/auth/token"}

    @app.post("/auth/token")
    async def token(request: Request) -> Response:
        form = {k: v[0] for k, v in parse_qs((await request.body()).decode()).items()}
        if form.get("grant_type") != "client_credentials":
            return JSONResponse({"error": "unsupported_grant_type"}, 400)
        client = form.get("client_id", "")
        given = form.get("client_secret", "").encode()
        if not hmac.compare_digest(clients.get(client, secrets.token_hex()).encode(), given):
            return JSONResponse({"error": "invalid_client"}, 401)
        fresh = secrets.token_urlsafe(32)
        tokens[fresh] = (client, time.monotonic() + _TOKEN_SECONDS)
        return JSONResponse(
            {"access_token": fresh, "token_type": "Bearer", "expires_in": _TOKEN_SECONDS}
        )

    @app.get("/notifiers")
    async def notifiers(request: Request) -> dict[str, bool]:
        who(request)
        return {"WEBHOOK": True}

    @app.get("/{kind}")
    async def search(
        request: Request, kind: str, skip: int = 0, limit: int = 50, active: bool = False
    ) -> list[dict[str, Any]]:
        who(request)
        found = list(collection(kind).values())
        for field in ("programID", "eventID", "venName", "clientName"):
            if (value := request.query_params.get(field)) is not None:
                found = [item for item in found if item.get(field) == value]
        if active:
            now = time.time()
            found = [item for item in found if not _over(item, now)]
        return found[max(0, skip) :][: min(50, max(0, limit))]

    @app.post("/{kind}", status_code=201)
    async def create(request: Request, kind: str) -> dict[str, Any]:
        client = who(request)
        items = collection(kind)
        may_write(client, kind)
        body = await body_of(request, kind)
        name = _KINDS[kind][1]
        if name in ("programName", "venName") and any(
            i[name] == body[name] for i in items.values()
        ):
            raise Problem(409, f"{name} is taken")
        if kind == "subscriptions":
            await verify(request, body)
        now = format_time(time.time(), "microseconds")
        item = {
            **body,
            "id": f"{kind[:-1]}-{next(numbers)}",
            "createdDateTime": now,
            "modificationDateTime": now,
            "objectType": _KINDS[kind][0],
        }
        if client == SITE:
            item["clientID"] = client
        items[item["id"]] = item
        announce(request, kind, "CREATE", item)
        return item

    @app.get("/{kind}/{name}")
    async def read(request: Request, kind: str, name: str) -> dict[str, Any]:
        who(request)
        if (item := collection(kind).get(name)) is None:
            raise Problem(404, "there is nothing here")
        return item

    @app.put("/{kind}/{name}")
    async def update(request: Request, kind: str, name: str) -> dict[str, Any]:
        client = who(request)
        if (item := collection(kind).get(name)) is None:
            raise Problem(404, "there is nothing here")
        may_write(client, kind)
        kept: dict[str, Any] = {
            key: item[key]
            for key in ("id", "createdDateTime", "objectType", "clientID")
            if key in item
        }
        changed = format_time(time.time(), "microseconds")
        item = {**await body_of(request, kind), **kept, "modificationDateTime": changed}
        store[kind][name] = item
        announce(request, kind, "UPDATE", item)
        return item

    @app.delete("/{kind}/{name}")
    async def delete(request: Request, kind: str, name: str) -> dict[str, Any]:
        client = who(request)
        if name not in collection(kind):
            raise Problem(404, "there is nothing here")
        may_write(client, kind)
        item = store[kind].pop(name)
        announce(request, kind, "DELETE", item)
        return item

    return app
