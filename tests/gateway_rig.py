"""Starts stand-in servers and a gateway on free local ports."""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import socket
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, replace
from typing import Any

import aiohttp
import uvicorn
from ebb.gateway import stand_in
from ebb.gateway.app import Gateway, create_app
from ebb.gateway.config import Config, ServerConfig
from openai import AsyncOpenAI, DefaultAsyncHttpxClient

OPERATOR = "operator-key-for-tests"


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


@contextlib.asynccontextmanager
async def serving(app: Any, port: int = 0, host: str = "127.0.0.1") -> AsyncIterator[str]:
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((host, port))
        config = uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=1)
        server = uvicorn.Server(config)
        task = asyncio.create_task(server.serve(sockets=[listener]))
        while not server.started:
            await asyncio.sleep(0.01)
        try:
            yield f"http://{host}:{listener.getsockname()[1]}"
        finally:
            server.should_exit = True
            await task


def client(url: str, key: str = "none") -> AsyncOpenAI:
    """OpenAI's own client. It asks once, so that no failed answer goes unnoticed.

    Now and then the library below it (anyio 4.15 on Python 3.13) never finishes opening a
    connection, long before anything is sent. So only that step is tried again.
    """
    http = importlib.import_module(DefaultAsyncHttpxClient.__mro__[1].__module__.split(".")[0])
    transport = http.AsyncHTTPTransport(retries=5)
    return AsyncOpenAI(
        base_url=f"{url}/v1",
        api_key=key,
        max_retries=0,
        http_client=DefaultAsyncHttpxClient(
            transport=transport, timeout=http.Timeout(60, connect=2)
        ),
    )


@dataclass
class Rig:
    gateway: Gateway
    url: str
    servers: str
    http: aiohttp.ClientSession

    def client(self, key: str = "none") -> AsyncOpenAI:
        return client(self.url, key)

    async def operate(self, method: str, path: str, **options: Any) -> tuple[int, Any]:
        headers = {"Authorization": f"Bearer {OPERATOR}"}
        async with self.http.request(method, self.url + path, headers=headers, **options) as reply:
            return reply.status, await reply.json()


@contextlib.asynccontextmanager
async def rig(
    servers: int = 4, speed: float = 1.0, push: bool = False, **options: Any
) -> AsyncIterator[Rig]:
    port = free_port()
    if push:
        url = f"http://127.0.0.1:{port}/openadr/notify"
        options["grid"] = replace(options["grid"], callback_url=url)
    async with serving(stand_in.create_app(servers, speed)) as backend:
        config = Config(
            servers=tuple(
                ServerConfig(f"{backend}/{i}", f"{backend}/{i}/agent") for i in range(servers)
            ),
            operator_key=OPERATOR,
            speed=speed,
            **options,
        )
        app = create_app(config)
        async with serving(app, port) as url, aiohttp.ClientSession() as http:
            found = Rig(app.state.gateway, url, backend, http)
            await until(lambda: len(found.gateway.fleet.working) == servers)
            yield found


async def until(ready: Callable[[], bool], seconds: float = 10) -> None:
    end = time.monotonic() + seconds
    while not ready():
        if time.monotonic() > end:
            raise TimeoutError("it never happened")
        await asyncio.sleep(0.01)
