"""Finds the AI servers in a Kubernetes cluster, and the agents on their machines.

The gateway asks Kubernetes which pods have the right labels and is told about every change. If
Kubernetes does not answer, the gateway goes on with the servers that it knows.
"""

from __future__ import annotations

import asyncio
import json
import logging
import ssl
from collections.abc import AsyncIterator, Callable
from typing import Any

import aiohttp

from ebb.gateway.config import ClusterConfig
from ebb.gateway.machines import Agent
from ebb.gateway.servers import LiveFleet, LiveServer

log = logging.getLogger("ebb.gateway")

_FAILURES = (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError, KeyError, TypeError)
_WATCH_SECONDS = 300
_Pods = dict[str, dict[str, Any]]


class _StartOver(Exception):
    """Kubernetes has forgotten the changes since the last list."""


async def _lines(content: aiohttp.StreamReader) -> AsyncIterator[bytes]:
    """The lines of a long answer. A line may be longer than aiohttp's own limit."""
    left = b""
    async for part in content.iter_any():
        *lines, left = (left + part).split(b"\n")
        for line in lines:
            yield line


class Pods:
    """The pods that have certain labels, kept up to date."""

    def __init__(
        self,
        config: ClusterConfig,
        session: aiohttp.ClientSession,
        namespace: str,
        labels: str,
        changed: Callable[[], None],
    ) -> None:
        self.found: _Pods | None = None  # Until the first answer.
        self._config = config
        self._session = session
        self._url = f"{config.api}/api/v1/namespaces/{namespace}/pods"
        self._labels = labels
        self._changed = changed
        folder = config.credentials
        self._ssl: ssl.SSLContext | bool = True
        if (folder / "ca.crt").exists():
            self._ssl = ssl.create_default_context(cafile=str(folder / "ca.crt"))

    def _open(self, seconds: float, **query: str) -> Any:
        # Kubernetes replaces the token from time to time.
        token = (self._config.credentials / "token").read_text().strip()
        return self._session.get(
            self._url,
            params={"labelSelector": self._labels, **query},
            headers={"Authorization": f"Bearer {token}"},
            timeout=aiohttp.ClientTimeout(total=seconds, sock_connect=5),
            ssl=self._ssl,
        )

    async def _list(self) -> str:
        async with self._open(30) as reply:
            reply.raise_for_status()
            found = await reply.json()
        self.found = {pod["metadata"]["uid"]: pod for pod in found["items"]}
        self._changed()
        return str(found["metadata"]["resourceVersion"])

    async def _watch(self, version: str) -> str:
        """Follow the changes since this version. Returns the last one when the time is up."""
        assert self.found is not None
        async with self._open(
            _WATCH_SECONDS + 30,
            watch="1",
            resourceVersion=version,
            allowWatchBookmarks="true",
            timeoutSeconds=str(_WATCH_SECONDS),
        ) as reply:
            if reply.status == 410:
                raise _StartOver
            reply.raise_for_status()
            async for line in _lines(reply.content):
                change = json.loads(line)
                pod = change["object"]
                if change["type"] == "ERROR":
                    raise _StartOver
                version = pod["metadata"]["resourceVersion"]
                if change["type"] == "BOOKMARK":
                    continue
                if change["type"] == "DELETED":
                    self.found.pop(pod["metadata"]["uid"], None)
                else:
                    self.found[pod["metadata"]["uid"]] = pod
                self._changed()
        return version

    async def run(self) -> None:
        version: str | None = None
        while True:
            try:
                if version is None:
                    version = await self._list()
                version = await self._watch(version)
            except _StartOver:
                version = None
            except _FAILURES as error:
                log.warning("no news from Kubernetes about %s: %r", self._labels, error)
                version = None
                await asyncio.sleep(2)


def _address(pod: dict[str, Any], port: int) -> str | None:
    """Where the pod can be reached, or None if it does not run."""
    status = pod.get("status") or {}
    if status.get("phase") != "Running" or not (ip := status.get("podIP")):
        return None
    return f"http://[{ip}]:{port}" if ":" in ip else f"http://{ip}:{port}"


class Cluster:
    """Keeps the gateway's list of servers and machines equal to what runs in the cluster."""

    def __init__(
        self,
        config: ClusterConfig,
        fleet: LiveFleet,
        session: aiohttp.ClientSession,
        agent_key: str | None,
    ) -> None:
        self._config = config
        self._fleet = fleet
        self._session = session
        self._agent_key = agent_key
        self._servers: dict[str, LiveServer] = {}
        self._agents: dict[str, Agent] = {}  # By the name of their machine.
        self._server_pods = Pods(
            config, session, config.namespace, config.servers, self._look_at_servers
        )
        self._agent_pods = Pods(
            config, session, config.agent_namespace, config.agents, self._look_at_agents
        )

    async def run(self) -> None:
        await asyncio.gather(self._server_pods.run(), self._agent_pods.run())

    def _look_at_servers(self) -> None:
        pods = self._server_pods.found or {}
        for uid in set(self._servers) - set(pods):
            server = self._servers.pop(uid)
            log.info("%s has gone", server.url)
            self._fleet.remove(server)
        for uid, pod in pods.items():
            address = _address(pod, self._config.server_port)
            server_or_none = self._servers.get(uid)
            if server_or_none is None:
                if address is None or "deletionTimestamp" in pod["metadata"]:
                    continue
                server = LiveServer(address, self._session)
                log.info("%s is new: %s", address, pod["metadata"]["name"])
                self._servers[uid] = server
                self._fleet.settle(server, self._agents.get(pod["spec"]["nodeName"]))
                self._fleet.add(server)
            elif address is None or "deletionTimestamp" in pod["metadata"]:
                self._fleet.dismiss(server_or_none)

    def _look_at_agents(self) -> None:
        wanted: dict[str, str] = {}
        for pod in (self._agent_pods.found or {}).values():
            address = _address(pod, self._config.agent_port)
            if address is not None and "deletionTimestamp" not in pod["metadata"]:
                wanted[pod["spec"]["nodeName"]] = address
        for node, agent in list(self._agents.items()):
            if wanted.get(node) != agent.url:
                del self._agents[node]
                self._fleet.agents.remove(agent)
        for node, address in wanted.items():
            if node not in self._agents:
                agent = Agent(address, self._session, self._agent_key)
                self._agents[node] = agent
                self._fleet.agents.append(agent)
        pods = self._server_pods.found or {}
        for uid, server in self._servers.items():
            if uid in pods:
                self._fleet.settle(server, self._agents.get(pods[uid]["spec"]["nodeName"]))
