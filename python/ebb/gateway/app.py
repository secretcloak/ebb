"""The HTTP side of the gateway.

Apps talk to it as they would to OpenAI or vLLM. The gateway decides when a request starts and on
which server, and passes everything else through.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal

import aiohttp
from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Gauge, Histogram
from prometheus_client.exposition import generate_latest
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ebb._engine import Phase, Priority
from ebb.gateway.cluster import Cluster
from ebb.gateway.config import Config, parse_priority
from ebb.gateway.control import NotReady, Operator
from ebb.gateway.copies import Copies, callback_token
from ebb.gateway.grid_link import GridLink
from ebb.gateway.servers import Job, LiveFleet, LiveServer, NoServer, State

log = logging.getLogger("ebb.gateway")

_LARGEST_BODY = 32 * 1024 * 1024
_ATTEMPTS = 3
_ANSWER = aiohttp.ClientTimeout(total=None, sock_connect=5)  # An answer may take any time.
# A held request may wait for hours, but most clients give up when they hear nothing for some
# minutes. So the gateway sends something harmless about this often. DeepSeek's API does the same.
_PATIENCE = 10.0
_SECONDS = (0.1, 0.25, 0.5, 1, 2.5, 5, 10, 20, 40, 80, 160, 320)

# OpenAI's own way to say how soon an answer is needed.
_TIERS = {
    "priority": Priority.URGENT,
    "fast": Priority.URGENT,
    "default": Priority.STANDARD,
    "flex": Priority.FLEXIBLE,
}


_Opened = tuple[aiohttp.ClientResponse, bytes]  # A server's answer, and the start of its body.


class ApiError(Exception):
    def __init__(self, status: int, message: str, kind: str, retry_after: int | None = None):
        super().__init__(message)
        self.status = status
        self.kind = kind
        self.retry_after = retry_after


class ClientGone(Exception):
    """Nobody is waiting for the answer any more."""


class ServerLost(Exception):
    """The server failed before the client got any of the answer."""


class EventRequest(BaseModel):
    """A grid event: a level in watts, or a cut as a share of the last minute's power."""

    model_config = ConfigDict(extra="forbid")

    watts: float | None = Field(None, gt=0)
    cut: float | None = Field(None, gt=0, lt=1)
    minutes: float = Field(gt=0, le=24 * 60)

    @model_validator(mode="after")
    def _one_of_two(self) -> EventRequest:
        if (self.watts is None) == (self.cut is None):
            raise ValueError("give either watts or cut")
        return self


class TrainingReport(BaseModel):
    """What a training job says about itself once a second."""

    model_config = ConfigDict(extra="forbid")

    state: Literal["training", "saving", "paused"]
    steps: int = Field(ge=0)
    saved_steps: int = Field(ge=0)


class BuildingReport(BaseModel):
    """What the building management system measured, about every five seconds."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    cooling_watts: float = Field(ge=0)
    losses_watts: float | None = Field(None, ge=0)


class BatteryReport(BaseModel):
    """What the controls of the battery measured, about every second."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    watts: float  # That it adds to the power of the site, so less than zero while it helps.
    left_watt_hours: float = Field(ge=0)  # That it can still give.
    full: bool


class Metrics:
    def __init__(
        self, fleet: LiveFleet, operator: Operator, grid: GridLink | None, copies: Copies | None
    ) -> None:
        self.registry = CollectorRegistry()
        self._fleet = fleet
        self._operator = operator
        self._grid = grid
        self._copies = copies

        def gauge(name: str, about: str, labels: tuple[str, ...] = ()) -> Gauge:
            return Gauge(name, about, labels, registry=self.registry)

        self._watts = gauge("ebb_power_watts", "Average power of the site in the last second")
        self._target = gauge("ebb_target_watts", "Most power allowed during a grid event, or 0")
        self._shortfall = gauge("ebb_shortfall_watts", "How far the target is out of reach")
        self._event = gauge("ebb_event_active", "1 during a grid event")
        self._held = gauge("ebb_held_requests", "Flexible requests waiting in line")
        self._servers = gauge("ebb_servers", "Servers in each state", ("state",))
        self._metered = gauge("ebb_metered_servers", "Servers whose power is measured by an agent")
        self._silence = gauge(
            "ebb_grid_silence_seconds", "Since the grid operator's server last answered"
        )
        self._leading = gauge("ebb_leading", "1 if this copy of the gateway steers")
        self._takeovers = gauge("ebb_takeovers", "How often this copy has begun to steer")
        self._training = gauge("ebb_training_watts", "Power of a training job", ("job",))
        self._paused = gauge("ebb_training_paused", "1 if the job waits at a saved point", ("job",))
        self._steps = gauge("ebb_training_steps", "Steps that the job has done", ("job",))
        self._cooling = gauge("ebb_cooling_watts", "Power of the cooling")
        self._losses = gauge("ebb_losses_watts", "Power lost on the way to the machines")
        self._warmer = gauge("ebb_cooling_warmer_kelvin", "How much warmer the water may be")
        self._battery = gauge("ebb_battery_watts", "Power of the battery, negative while it helps")
        self._left = gauge("ebb_battery_left_watt_hours", "Energy that the battery can still give")
        self._started = time.monotonic()
        self.requests = Counter(
            "ebb_requests", "Requests answered", ("priority", "status"), registry=self.registry
        )
        self.tokens = Counter(
            "ebb_answer_tokens", "Tokens written", ("priority",), registry=self.registry
        )
        self.first_token = Histogram(
            "ebb_first_token_seconds",
            "From arrival to the first token of a streamed answer",
            ("priority",),
            buckets=_SECONDS,
            registry=self.registry,
        )
        self.total = Histogram(
            "ebb_answer_seconds",
            "From arrival to the end of the answer",
            ("priority",),
            buckets=_SECONDS,
            registry=self.registry,
        )

    def page(self) -> bytes:
        status = self._operator.status()
        self._watts.set(status["watts"])
        self._target.set(status["target_watts"] or 0)
        self._shortfall.set(status["shortfall_watts"])
        self._event.set(status["phase"] == "event")
        self._held.set(status["held_requests"])
        self._metered.set(status["metered_servers"])
        self._leading.set(self._fleet.others.leading)
        self._takeovers.set(0 if self._copies is None else self._copies.takeovers)
        if self._grid is not None:
            silence = self._grid.status()["seconds_since_contact"]
            self._silence.set(time.monotonic() - self._started if silence is None else silence)
        for state in State:
            count = sum(server.state is state for server in self._fleet.servers)
            self._servers.labels(state.value).set(count)
        for job in status["training"]:
            self._training.labels(job["name"]).set(job["watts"])
            self._paused.labels(job["name"]).set(job["state"] == "paused")
            self._steps.labels(job["name"]).set(job["steps"])
        if (building := status["building"]) is not None:
            self._cooling.set(building["cooling_watts"])
            self._losses.set(building["losses_watts"])
            self._warmer.set(building["warmer_kelvin"])
        if (battery := status["battery"]) is not None:
            self._battery.set(battery["watts"])
            self._left.set(battery["left_watt_hours"])
        return generate_latest(self.registry)


class Gateway:
    def __init__(self, config: Config, session: aiohttp.ClientSession) -> None:
        self.config = config
        self.session = session
        self.fleet = LiveFleet(config, session)
        self.operator = Operator(config, self.fleet)
        self.cluster = (
            Cluster(config.cluster, self.fleet, session, config.agent_key)
            if config.cluster
            else None
        )
        token = callback_token(config.copies_key) if config.copies_key else None
        self.grid = (
            GridLink(config.grid, self.operator, session, self.fleet, token)
            if config.grid
            else None
        )
        self.copies = None
        if config.cluster and config.cluster.lease is not None:
            self.copies = Copies(config, self.fleet, self.operator, self.grid, session)
            self.fleet.others = self.copies
        self.metrics = Metrics(self.fleet, self.operator, self.grid, self.copies)
        self._characters_per_token = 4.0

    def retire(self) -> None:
        """The gateway is about to stop, once the answers that have begun are finished."""
        if self.copies is not None:
            self.copies.retire()

    # Who is asking, and how soon do they need it?

    def priority_of(self, request: Request, body: dict[str, Any]) -> Priority:
        wanted = None
        if (label := request.headers.get("x-ebb-priority")) is not None:
            try:
                wanted = parse_priority(label)
            except ValueError as error:
                raise ApiError(400, str(error), "invalid_request_error") from None
        elif body.get("service_tier") in _TIERS:
            wanted = _TIERS[body["service_tier"]]
        if not self.config.clients:
            return self.config.default_priority if wanted is None else wanted
        key = _bearer(request)
        client = next((c for c in self.config.clients if _same(c.key, key)), None)
        if client is None:
            raise ApiError(401, "Incorrect API key provided", "invalid_api_key")
        # A client may say that it can wait longer, but not that it is more urgent than agreed.
        if wanted is None or wanted.value < client.priority.value:
            return client.priority
        return wanted

    def check_operator(self, request: Request) -> None:
        if self.config.operator_key is None:
            raise ApiError(403, "No operator key is configured", "permission_error")
        if not _same(self.config.operator_key, _bearer(request)):
            raise ApiError(401, "Incorrect operator key", "invalid_api_key")

    def check_trainer(self, request: Request) -> None:
        key = self.config.training_key
        if key is not None and not _same(key, _bearer(request)):
            raise ApiError(401, "Incorrect training key", "invalid_api_key")

    def check_building(self, request: Request) -> None:
        key = self.config.building_key
        if key is not None and not _same(key, _bearer(request)):
            raise ApiError(401, "Incorrect building key", "invalid_api_key")

    def check_battery(self, request: Request) -> None:
        key = self.config.battery_key
        if key is not None and not _same(key, _bearer(request)):
            raise ApiError(401, "Incorrect battery key", "invalid_api_key")

    async def ask_leader(self, request: Request) -> Response | None:
        """Pass a question about steering on to the copy that steers, unless this one does."""
        if self.fleet.others.leading:
            return None
        url = self.copies.leader_url if self.copies is not None else None
        if url is None or "x-ebb-relayed" in request.headers:
            raise ApiError(503, "No copy of the gateway steers", "server_error", retry_after=1)
        headers = {
            name: value
            for name in ("authorization", "content-type")
            if (value := request.headers.get(name)) is not None
        }
        try:
            async with self.session.request(
                request.method,
                url + request.url.path,
                data=await request.body(),
                headers={**headers, "X-Ebb-Relayed": "1"},
                timeout=aiohttp.ClientTimeout(total=5),
            ) as reply:
                return Response(
                    await reply.read(), reply.status, media_type=reply.headers.get("Content-Type")
                )
        except (aiohttp.ClientError, asyncio.TimeoutError):
            raise ApiError(
                503, "The copy that steers does not answer", "server_error", retry_after=1
            ) from None

    def check_copy(self, request: Request) -> Copies:
        if self.copies is None:
            raise ApiError(404, "This gateway has no copies", "not_found")
        if not _same(self.config.copies_key or "", _bearer(request)):
            raise ApiError(401, "Incorrect key", "invalid_api_key")
        return self.copies

    # Prompt lengths are guessed from the text and corrected by what the servers report.

    def _prompt_tokens(self, body: dict[str, Any]) -> tuple[int, int]:
        content = body.get("messages", body.get("prompt", ""))
        characters = len(content) if isinstance(content, str) else _text_length(content)
        return characters, max(1, round(characters / self._characters_per_token))

    def _learn(self, characters: int, usage: dict[str, Any]) -> None:
        if (tokens := usage.get("prompt_tokens") or 0) > 0 and characters > 0:
            measured = min(20.0, max(0.5, characters / tokens))
            self._characters_per_token += 0.02 * (measured - self._characters_per_token)

    async def _open(self, job: Job, path: str, body: dict[str, Any]) -> _Opened:
        """Start an answer. A server that fails before the first byte is replaced by another."""
        avoid: list[LiveServer] = []
        headers = {}
        if self.config.server_key:
            headers["Authorization"] = f"Bearer {self.config.server_key}"
        while True:
            try:
                server = await self.fleet.place(job, avoid)
            except NoServer:
                raise ApiError(
                    503, "No AI server is available", "server_error", retry_after=5
                ) from None
            upstream = None
            try:
                upstream = await self.session.post(
                    server.url + path, json=body, headers=headers, timeout=_ANSWER
                )
                if upstream.status >= 500:
                    raise ServerLost(f"status {upstream.status}")
                if body.get("stream") and upstream.status == 200:
                    first = await upstream.content.readany()
                    if not first:
                        raise ServerLost("an empty answer")
                else:
                    first = await upstream.read()
                return upstream, first
            except (aiohttp.ClientError, asyncio.TimeoutError, ServerLost) as error:
                log.warning("%s failed: %s", server.url, error or type(error).__name__)
                if upstream is not None:
                    upstream.close()
                server.lost()
                server.leave(job)
                avoid.append(server)
                if len(avoid) == _ATTEMPTS:
                    raise ApiError(502, "The AI servers failed to answer", "server_error") from None
            except BaseException:
                if upstream is not None:
                    upstream.close()
                server.leave(job)
                raise

    def count(self, job: Job, status: int, tokens: int = 0) -> None:
        name = job.priority.name.lower()
        self.metrics.requests.labels(name, str(status)).inc()
        self.metrics.tokens.labels(name).inc(tokens)
        if status == 200:
            self.metrics.total.labels(name).observe(time.monotonic() - job.arrival)

    def finish(self, job: Job, status: int, characters: int, usage: dict[str, Any]) -> None:
        tokens = int(usage.get("completion_tokens") or 0)
        if tokens > 0:
            self.fleet.finish(job, tokens)
            self._learn(characters, usage)
        self.count(job, status, tokens)

    async def answer(self, request: Request, path: str) -> Response:
        body = await _read_json(request)
        priority = self.priority_of(request, body)
        body.pop("service_tier", None)
        characters, prompt_tokens = self._prompt_tokens(body)
        job = Job(priority, prompt_tokens)
        exchange = Exchange(self, job, characters, bool(body.get("stream")))
        if exchange.streams:
            options = body.get("stream_options") or {}
            exchange.wants_usage = bool(options.get("include_usage"))
            body["stream_options"] = {**options, "include_usage": True}
        self.fleet.arrive(job)
        opening = asyncio.ensure_future(self._open(job, path, body))
        patience = _PATIENCE if priority is Priority.FLEXIBLE else None
        try:
            ready = await _unless_gone(request, opening, job, patience)
        except ClientGone:
            self.count(job, 499)
            raise
        if not ready:
            media_type = "text/event-stream" if exchange.streams else "application/json"
            return StreamingResponse(exchange.after(opening), 200, exchange.headers, media_type)
        try:
            upstream, first = opening.result()
        except ApiError as error:
            self.count(job, error.status)
            raise
        media_type = upstream.headers.get("Content-Type", "application/json")
        if exchange.streams and upstream.status == 200:
            parts = exchange.stream(upstream, first)
            return StreamingResponse(parts, 200, exchange.headers, media_type)
        exchange.close(upstream, upstream.status, _usage_of(first))
        return Response(first, upstream.status, exchange.headers, media_type)

    async def models(self) -> Response:
        for server in self.fleet.working:
            try:
                async with self.session.get(
                    f"{server.url}/v1/models", timeout=aiohttp.ClientTimeout(total=5)
                ) as response:
                    if response.status == 200:
                        return Response(await response.read(), media_type="application/json")
            except (aiohttp.ClientError, asyncio.TimeoutError):
                continue
        raise ApiError(503, "No AI server is available", "server_error", retry_after=5)


class Exchange:
    """The way back: hands the answer of a server to the client."""

    def __init__(self, gateway: Gateway, job: Job, characters: int, streams: bool) -> None:
        self._gateway = gateway
        self._job = job
        self._characters = characters
        self.streams = streams
        self.wants_usage = False
        self.headers = {"X-Ebb-Priority": job.priority.name.lower()}

    def close(self, upstream: aiohttp.ClientResponse, status: int, usage: dict[str, Any]) -> None:
        upstream.close()
        assert self._job.server is not None
        self._job.server.leave(self._job)
        self._gateway.finish(self._job, status, self._characters, usage)

    async def stream(self, upstream: aiohttp.ClientResponse, first: bytes) -> AsyncIterator[bytes]:
        job = self._job
        job.first_token = time.monotonic()
        name = job.priority.name.lower()
        self._gateway.metrics.first_token.labels(name).observe(job.first_token - job.arrival)
        usage: dict[str, Any] = {}
        events = 0
        status = 499  # The client left early, unless something else happens.
        try:
            async for event in _events(first, upstream):
                events += 1
                if b'"usage"' in event and (found := _usage_of(event[len(b"data:") :])):
                    usage = found
                    if not self.wants_usage and _has_no_choices(event):
                        continue
                yield event
            status = 200
        except aiohttp.ClientError as error:
            assert job.server is not None
            log.warning("%s broke off an answer: %s", job.server.url, error)
            status = 502
            job.server.lost()
            yield self._explain("The AI server broke off")
        finally:
            self.close(upstream, status, usage or {"completion_tokens": events})

    async def after(self, opening: asyncio.Future[_Opened]) -> AsyncIterator[bytes]:
        """Keep the client patient until the request may start, then answer it.

        The status is already sent by then, so a failure can only be explained in the body.
        """
        taken = False
        try:
            while not opening.done():
                yield b": waiting for a grid event to end\n\n" if self.streams else b"\n"
                await asyncio.wait((opening,), timeout=_PATIENCE)
            taken = True
            try:
                upstream, first = opening.result()
            except ApiError as error:
                self._gateway.count(self._job, error.status)
                yield self._explain(str(error))
                return
            if self.streams and upstream.status == 200:
                async for part in self.stream(upstream, first):
                    yield part
            else:
                self.close(upstream, upstream.status, _usage_of(first))
                yield b"data: " + first + b"\n\n" if self.streams else first
        finally:
            if not taken:
                self._gateway.count(self._job, 499)
                await _abandon(opening, self._job)

    def _explain(self, message: str) -> bytes:
        problem = json.dumps(_problem(message, "server_error")).encode()
        return b"data: " + problem + b"\n\n" if self.streams else problem


async def _abandon(opening: asyncio.Future[_Opened], job: Job) -> None:
    """Stop a request whose client has left, wherever it is by now."""
    if not opening.done():
        opening.cancel()
        await asyncio.wait((opening,))
    if not opening.cancelled() and opening.exception() is None:
        opening.result()[0].close()
        if job.server is not None:
            job.server.leave(job)


def _same(expected: str, given: str) -> bool:
    return hmac.compare_digest(expected.encode(), given.encode())


def _bearer(request: Request) -> str:
    scheme, _, key = request.headers.get("authorization", "").partition(" ")
    return key.strip() if scheme.lower() == "bearer" else ""


def _text_length(content: Any) -> int:
    """Characters of text in a prompt of any shape. A list of numbers counts as tokens."""
    if isinstance(content, str):
        return len(content)
    if isinstance(content, dict):
        return _text_length(content.get("content") or content.get("text") or "")
    if isinstance(content, list):
        return sum(4 if isinstance(part, int) else _text_length(part) for part in content)
    return 0


async def _read_json(request: Request) -> dict[str, Any]:
    raw = bytearray()
    async for part in request.stream():
        raw += part
        if len(raw) > _LARGEST_BODY:
            raise ApiError(413, "The request is too large", "invalid_request_error")
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError):
        body = None
    if not isinstance(body, dict):
        raise ApiError(400, "The body is not a JSON object", "invalid_request_error")
    return body


async def _unless_gone(
    request: Request, opening: asyncio.Future[_Opened], job: Job, seconds: float | None
) -> bool:
    """Wait for the first part of the answer, but only while the client listens.

    Returns whether it came in time.
    """

    async def hang_up() -> None:
        while (await request.receive())["type"] != "http.disconnect":
            pass

    leaving = asyncio.ensure_future(hang_up())
    left = True
    try:
        await asyncio.wait((opening, leaving), timeout=seconds, return_when=asyncio.FIRST_COMPLETED)
        left = leaving.done() and not opening.done()
    finally:
        leaving.cancel()
        if left:
            await _abandon(opening, job)
    if left:
        raise ClientGone
    return opening.done()


async def _events(first: bytes, upstream: aiohttp.ClientResponse) -> AsyncIterator[bytes]:
    """Cut a stream of server-sent events into whole events."""
    left = first
    while True:
        *events, left = left.split(b"\n\n")
        for event in events:
            yield event + b"\n\n"
        part = await upstream.content.readany()
        if not part:
            break
        left += part
    if left.strip():
        yield left


def _usage_of(raw: bytes) -> dict[str, Any]:
    try:
        usage = json.loads(raw).get("usage")
    except (ValueError, AttributeError):
        return {}
    return usage if isinstance(usage, dict) else {}


def _has_no_choices(event: bytes) -> bool:
    return not json.loads(event[len(b"data:") :]).get("choices")


def _problem(message: str, kind: str) -> dict[str, Any]:
    return {"error": {"message": message, "type": kind, "param": None, "code": None}}


def create_app(config: Config) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # vLLM closes a connection that has been idle for 5 seconds. A request that is sent just
        # then gets lost, so the gateway closes it first.
        connector = aiohttp.TCPConnector(limit=0, keepalive_timeout=4)
        async with aiohttp.ClientSession(connector=connector) as session:
            gateway = Gateway(config, session)
            app.state.gateway = gateway
            gateway.fleet.start()
            tasks = [asyncio.ensure_future(gateway.operator.run())]
            if gateway.cluster is not None:
                tasks.append(asyncio.ensure_future(gateway.cluster.run()))
            if gateway.grid is not None:
                tasks.append(asyncio.ensure_future(gateway.grid.run()))
            if gateway.copies is not None:
                tasks.append(asyncio.ensure_future(gateway.copies.run()))
            try:
                yield
            finally:
                if gateway.copies is not None:
                    await gateway.copies.retired()
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                await gateway.fleet.stop()

    app = FastAPI(title="Ebb gateway", lifespan=lifespan)

    def gateway(request: Request) -> Gateway:
        found: Gateway = request.app.state.gateway
        return found

    def operator(request: Request) -> Operator:
        found = gateway(request)
        found.check_operator(request)
        return found.operator

    @app.exception_handler(ApiError)
    async def explain(_: Request, error: ApiError) -> Response:
        headers = {} if error.retry_after is None else {"Retry-After": str(error.retry_after)}
        return JSONResponse(_problem(str(error), error.kind), error.status, headers)

    @app.exception_handler(ClientGone)
    async def nobody_listens(_: Request, __: ClientGone) -> Response:
        return Response(status_code=499)

    @app.post("/v1/chat/completions")
    async def chat(request: Request) -> Response:
        return await gateway(request).answer(request, "/v1/chat/completions")

    @app.post("/v1/completions")
    async def completions(request: Request) -> Response:
        return await gateway(request).answer(request, "/v1/completions")

    @app.get("/v1/models")
    async def models(request: Request) -> Response:
        return await gateway(request).models()

    @app.get("/healthz")
    async def health(request: Request) -> Response:
        # A new copy waits until it knows which servers it has to leave alone.
        fleet = gateway(request).fleet
        ready = fleet.others.informed and any(s.state is State.AWAKE for s in fleet.servers)
        return Response(status_code=200 if ready else 503)

    @app.get("/metrics")
    async def metrics(request: Request) -> Response:
        return Response(gateway(request).metrics.page(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/ebb/status")
    async def status(
        request: Request,
        operator: Operator = Depends(operator),  # noqa: B008
    ) -> Any:
        found = gateway(request)
        if (answer := await found.ask_leader(request)) is not None:
            return answer
        return {
            **operator.status(),
            "grid": None if found.grid is None else found.grid.status(),
            "copies": None if found.copies is None else found.copies.status(),
        }

    @app.post("/ebb/event", status_code=201)
    async def start(
        request: Request,
        event: EventRequest,
        operator: Operator = Depends(operator),  # noqa: B008
    ) -> Any:
        if (answer := await gateway(request).ask_leader(request)) is not None:
            return answer
        watts = event.watts
        if event.cut is not None:
            try:
                watts = operator.usual_watts * (1 - event.cut)
            except NotReady:
                raise ApiError(
                    409, "Power has not been measured for a minute yet", "not_ready", retry_after=60
                ) from None
        assert watts is not None
        operator.start_event(watts, event.minutes * 60)
        return operator.status()

    @app.delete("/ebb/event")
    async def end(
        request: Request,
        operator: Operator = Depends(operator),  # noqa: B008
    ) -> Any:
        if (answer := await gateway(request).ask_leader(request)) is not None:
            return answer
        if operator.phase is not Phase.EVENT:
            raise ApiError(404, "There is no grid event", "not_found")
        operator.end_event()
        return operator.status()

    @app.post("/ebb/training/{name}")
    async def training(request: Request, name: str, report: TrainingReport) -> Any:
        found = gateway(request)
        found.check_trainer(request)
        if (answer := await found.ask_leader(request)) is not None:
            return answer
        job = found.fleet.training.find(name)
        if job is None:
            raise ApiError(404, f"There is no training job {name!r} in the settings", "not_found")
        job.hear(report.state, report.steps, report.saved_steps)
        return {
            "pause": job.order.pause,
            "seconds_left": found.operator.seconds_left / found.operator.speed,
        }

    @app.post("/ebb/building")
    async def building(request: Request, report: BuildingReport) -> Any:
        found = gateway(request)
        found.check_building(request)
        if (answer := await found.ask_leader(request)) is not None:
            return answer
        if (live := found.fleet.building) is None:
            raise ApiError(404, "There is no building in the settings", "not_found")
        live.hear(report.cooling_watts, report.losses_watts)
        return {"warmer_kelvin": live.warmer_kelvin}

    @app.post("/ebb/battery")
    async def battery(request: Request, report: BatteryReport) -> Any:
        found = gateway(request)
        found.check_battery(request)
        if (answer := await found.ask_leader(request)) is not None:
            return answer
        if (live := found.fleet.battery) is None:
            raise ApiError(404, "There is no battery in the settings", "not_found")
        live.hear(report.watts, report.left_watt_hours, report.full)
        return live.orders()

    # The grid operator's server may tell the gateway that something has changed. The message itself
    # is not trusted. It only makes the gateway look at once.

    @app.get("/openadr/notify")
    async def prove_the_address(request: Request, echo: str) -> Response:
        if gateway(request).grid is None:
            raise ApiError(404, "There is no link to a grid operator", "not_found")
        return Response(echo, media_type="text/plain")

    @app.post("/openadr/notify")
    async def look_now(request: Request) -> Response:
        grid = gateway(request).grid
        if grid is None:
            raise ApiError(404, "There is no link to a grid operator", "not_found")
        if not _same(grid.callback_token, _bearer(request)):
            raise ApiError(401, "Incorrect token", "invalid_api_key")
        if (answer := await gateway(request).ask_leader(request)) is not None:
            return answer
        grid.look_now()
        return Response(status_code=200)

    # Copies of the gateway among themselves.

    @app.post("/ebb/copies/orders")
    async def orders(request: Request) -> dict[str, Any]:
        copies = gateway(request).check_copy(request)
        return copies.receive(await _read_json(request))

    @app.get("/ebb/copies/bound")
    async def bound(request: Request) -> dict[str, bool]:
        return {"bound": gateway(request).check_copy(request).bound()}

    return app
