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
from dataclasses import dataclass
from datetime import datetime, timezone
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


class Kubernetes:
    """Asks the Kubernetes API, as the account that the gateway's pod has."""

    def __init__(self, config: ClusterConfig, session: aiohttp.ClientSession) -> None:
        self._api = config.api
        self._session = session
        self._folder = config.credentials
        self._ssl: ssl.SSLContext | bool = True
        if (self._folder / "ca.crt").exists():
            self._ssl = ssl.create_default_context(cafile=str(self._folder / "ca.crt"))

    def ask(
        self,
        method: str,
        path: str,
        timeout: aiohttp.ClientTimeout,
        query: dict[str, str] | None = None,
        body: Any = None,
    ) -> Any:
        # Kubernetes replaces the token from time to time.
        token = (self._folder / "token").read_text().strip()
        return self._session.request(
            method,
            self._api + path,
            params=query,
            json=body,
            headers={"Authorization": f"Bearer {token}"},
            timeout=timeout,
            ssl=self._ssl,
        )


@dataclass(frozen=True)
class Record:
    """What Kubernetes has written down about who steers."""

    holder: str  # Empty if nobody does.
    term: int
    version: str
    whole: dict[str, Any]


class Taken(Exception):
    """Someone else has changed the record in the meantime."""


class Lease:
    """The record in Kubernetes that names the copy of the gateway that steers."""

    def __init__(self, kubernetes: Kubernetes, config: ClusterConfig) -> None:
        self._kubernetes = kubernetes
        self._seconds = config.lease_seconds
        group = "/apis/coordination.k8s.io/v1"
        self._path = f"{group}/namespaces/{config.agent_namespace}/leases/{config.lease}"
        self._timeout = aiohttp.ClientTimeout(total=config.lease_seconds / 3)

    @staticmethod
    def _record(found: dict[str, Any]) -> Record:
        spec = found.get("spec") or {}
        return Record(
            spec.get("holderIdentity") or "",
            int(spec.get("leaseTransitions") or 0),
            str(found["metadata"]["resourceVersion"]),
            found,
        )

    async def read(self) -> Record:
        async with self._kubernetes.ask("GET", self._path, self._timeout) as reply:
            reply.raise_for_status()
            return self._record(await reply.json())

    async def write(self, last: Record, holder: str, term: int) -> Record:
        """Replace the record, but only if it still is as it was."""
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        spec = {
            **(last.whole.get("spec") or {}),
            "holderIdentity": holder,
            "leaseTransitions": term,
            "leaseDurationSeconds": max(1, round(self._seconds)),
            "renewTime": now,
        }
        if term != last.term:
            spec["acquireTime"] = now
        body = {**last.whole, "spec": spec}
        async with self._kubernetes.ask("PUT", self._path, self._timeout, body=body) as reply:
            if reply.status == 409:
                raise Taken
            reply.raise_for_status()
            return self._record(await reply.json())


class Pods:
    """The pods that have certain labels, kept up to date."""

    def __init__(
        self,
        kubernetes: Kubernetes,
        namespace: str,
        labels: str,
        changed: Callable[[], None],
    ) -> None:
        self.found: _Pods | None = None  # Until the first answer.
        self._kubernetes = kubernetes
        self._path = f"/api/v1/namespaces/{namespace}/pods"
        self._labels = labels
        self._changed = changed

    def _open(self, seconds: float, **query: str) -> Any:
        timeout = aiohttp.ClientTimeout(total=seconds, sock_connect=5)
        query = {"labelSelector": self._labels, **query}
        return self._kubernetes.ask("GET", self._path, timeout, query)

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


def address_of(pod: dict[str, Any], port: int) -> str | None:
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
        kubernetes = Kubernetes(config, session)
        self._servers: dict[str, LiveServer] = {}
        self._agents: dict[str, Agent] = {}  # By the name of their machine.
        self._server_pods = Pods(
            kubernetes, config.namespace, config.servers, self._look_at_servers
        )
        self._agent_pods = Pods(
            kubernetes, config.agent_namespace, config.agents, self._look_at_agents
        )

        self._job_pods = {
            job: Pods(kubernetes, config.namespace, job.config.pods, self._look_at_jobs)
            for job in fleet.training.all
            if job.config.pods is not None
        }

    async def run(self) -> None:
        pods = (self._server_pods, self._agent_pods, *self._job_pods.values())
        await asyncio.gather(*(kind.run() for kind in pods))

    def _look_at_jobs(self) -> None:
        """Find the agents on the machines of the training jobs."""
        for job, pods in self._job_pods.items():
            nodes = {
                pod["spec"].get("nodeName")
                for pod in (pods.found or {}).values()
                if (pod.get("status") or {}).get("phase") == "Running"
            }
            job.agents = [self._agents[node] for node in sorted(nodes & set(self._agents))]

    def _look_at_servers(self) -> None:
        pods = self._server_pods.found or {}
        for uid in set(self._servers) - set(pods):
            server = self._servers.pop(uid)
            log.info("%s has gone", server.url)
            self._fleet.remove(server)
        for uid, pod in pods.items():
            address = address_of(pod, self._config.server_port)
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
            address = address_of(pod, self._config.agent_port)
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
        self._look_at_jobs()
