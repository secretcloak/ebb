"""The gateway and a grid operator, talking OpenADR 3 over HTTP."""

import asyncio
import contextlib
import json
import re
import socket
import subprocess
import sys
import time
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import aiohttp
import pytest
from ebb import cli
from ebb._engine import Phase
from ebb.gateway import grid_operator
from ebb.gateway.config import GridConfig, parse
from ebb.gateway.control import PowerLog
from ebb.gateway.grid_desk import Desk
from ebb.gateway.grid_link import GridLink
from gateway_rig import Rig, rig, serving, until
from openadr_schema import check


class Checked:
    """Lets every message through and compares it with the official description."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self.problems: list[str] = []
        self.seen: set[tuple[str, str]] = set()
        self.silent = False

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if self.silent:
            raise ConnectionResetError
        sent = bytearray()
        got = bytearray()
        status = 0

        async def hear() -> Any:
            message = await receive()
            sent.extend(message.get("body", b""))
            return message

        async def say(message: Any) -> None:
            nonlocal status
            status = message.get("status", status)
            got.extend(message.get("body", b""))
            await send(message)

        await self.app(scope, hear, say)
        path = scope["path"]
        form = path == "/auth/token"
        request: Any = None
        if sent:
            request = (
                {k: v[0] for k, v in parse_qs(sent.decode()).items()} if form else json.loads(sent)
            )
        query = set(parse_qs(scope["query_string"].decode()))
        self.seen.add((scope["method"], path.split("/")[1]))
        try:
            check(scope["method"], path, query, request, status, json.loads(got))
        except AssertionError as problem:
            self.problems.append(str(problem))


class Staff(Desk):
    """The people at the grid operator."""

    def __init__(self, r: Rig, url: str, server: Checked, state: Any) -> None:
        super().__init__(r.http, url)
        self.rig = r
        self.url = url
        self.server = server
        self.store = state.store
        self.tokens = state.tokens

    async def limit(self, *kilowatts: float, seconds: float = 60, **fields: Any) -> str:
        return await self.ask(kilowatts, seconds, time.time(), **fields)


@contextlib.asynccontextmanager
async def linked(poll: float = 0.1, push: bool = False) -> AsyncIterator[Staff]:
    app = grid_operator.create_app("staff", "site-secret")
    server = Checked(app)
    async with serving(server) as url:
        grid = GridConfig(
            url, grid_operator.SITE, "site-secret", "north-hall", "Peak relief", poll_seconds=poll
        )
        async with rig(4, grid=grid, push=push) as r:
            staff = Staff(r, url, server, app.state)
            await staff.sign_in(grid_operator.STAFF, "staff")
            link = r.gateway.grid
            assert link is not None
            await until(lambda: link.status()["enrolled"] and r.gateway.operator.watts > 2000)
            yield staff
    assert server.problems == []


def test_a_site_follows_an_event_and_reports_what_it_did() -> None:
    async def main() -> None:
        async with linked() as staff:
            operator = staff.rig.gateway.operator
            reports = [
                {"payloadType": "DEMAND", "readingType": "MEAN", "units": "KW"},
                {"payloadType": "USAGE", "units": "KWH"},
                {"payloadType": "OPERATING_STATE"},
                {"payloadType": "VOLTAGE_THD"},  # The site cannot measure this.
            ]
            # Four idle servers draw 2.56 kW.
            name = await staff.limit(2.0, 1.8, seconds=2, reports=reports)
            await until(lambda: operator.phase is Phase.EVENT, 2)
            assert operator.status()["target_watts"] == 2000
            await until(lambda: operator.status()["target_watts"] == 1800, 3)
            await until(lambda: operator.phase is not Phase.EVENT, 4)
            await until(lambda: bool(staff.store["reports"]), 4)
            (report,) = staff.store["reports"].values()
            assert report["eventID"] == name
            assert report["clientName"] == "north-hall"
            types = [d["payloadType"] for d in report["payloadDescriptors"]]
            assert types == ["DEMAND", "USAGE", "OPERATING_STATE"]
            intervals = report["resources"][0]["intervals"]
            assert [interval["id"] for interval in intervals] == [0, 1]
            for interval in intervals:
                found = {p["type"]: p["values"][0] for p in interval["payloads"]}
                assert 1.6 < found["DEMAND"] < 2.7
                assert found["USAGE"] == pytest.approx(found["DEMAND"] * 2 / 3600, abs=0.0006)
                assert found["OPERATING_STATE"] == "RUNNING_CURTAILED"
            assert staff.server.seen >= {
                ("GET", "auth"),
                ("POST", "auth"),
                ("GET", "vens"),
                ("POST", "vens"),
                ("GET", "programs"),
                ("GET", "events"),
                ("POST", "events"),
                ("POST", "reports"),
            }

    asyncio.run(main())


def test_a_withdrawn_token_is_replaced() -> None:
    async def main() -> None:
        async with linked() as staff:
            staff.tokens.clear()
            await staff.sign_in(grid_operator.STAFF, "staff")
            await staff.limit(1.9)
            await until(lambda: staff.rig.gateway.operator.phase is Phase.EVENT, 2)

    asyncio.run(main())


def test_the_secret_never_goes_to_an_address_without_encryption() -> None:
    class Server:
        async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
            assert scope["path"] == "/auth/server"
            body = b'{"tokenURL": "http://vtn.example/token"}'
            headers = [(b"content-type", b"application/json")]
            await send({"type": "http.response.start", "status": 200, "headers": headers})
            await send({"type": "http.response.body", "body": body})

    async def main() -> None:
        async with serving(Server()) as url, rig(2) as r:
            config = GridConfig(url, "me", "secret", "north-hall")
            link = GridLink(config, r.gateway.operator, r.http)
            with pytest.raises(ValueError, match="https"):
                await link._fetch_token()

    asyncio.run(main())


def test_a_site_may_not_give_orders() -> None:
    async def main() -> None:
        async with linked() as staff:
            await staff.sign_in(grid_operator.SITE, "site-secret")
            with pytest.raises(ValueError, match="403"):
                await staff.limit(1.0)
            with pytest.raises(aiohttp.ClientResponseError, match="401"):
                await staff.sign_in(grid_operator.STAFF, "wrong")

    asyncio.run(main())


@pytest.mark.parametrize("how", ["delete", "empty"])
def test_a_cancelled_event_ends_at_once(how: str) -> None:
    async def main() -> None:
        async with linked() as staff:
            operator = staff.rig.gateway.operator
            name = await staff.limit(2.0)
            await until(lambda: operator.phase is Phase.EVENT, 2)
            if how == "delete":
                await staff.call("DELETE", f"/events/{name}")
            else:
                event = await staff.call("GET", f"/events/{name}")
                event["intervalPeriod"] = {"start": "0001-01-01T00:00:00Z", "duration": "PT0S"}
                await staff.call("PUT", f"/events/{name}", event)
            await until(lambda: operator.phase is not Phase.EVENT, 2)

    asyncio.run(main())


def test_an_event_goes_on_when_the_connection_is_lost() -> None:
    async def main() -> None:
        async with linked() as staff:
            operator = staff.rig.gateway.operator
            await staff.limit(2.0, seconds=3)
            await until(lambda: operator.phase is Phase.EVENT, 2)
            staff.server.silent = True
            await asyncio.sleep(1)
            assert operator.phase is Phase.EVENT
            await until(lambda: operator.phase is not Phase.EVENT, 4)
            staff.server.silent = False
            await staff.limit(1.9)
            await until(lambda: operator.phase is Phase.EVENT, 2)

    asyncio.run(main())


def test_a_limit_above_the_usual_power_changes_nothing() -> None:
    async def main() -> None:
        async with linked() as staff:
            await staff.limit(50.0)
            link = staff.rig.gateway.grid
            assert link is not None
            await until(lambda: any(event["active"] for event in link.status()["events"]))
            await asyncio.sleep(1)
            assert staff.rig.gateway.operator.phase is Phase.NORMAL
            assert not link.status()["cutting"]

    asyncio.run(main())


def test_the_more_important_event_wins_and_then_the_lower_limit() -> None:
    async def main() -> None:
        async with linked() as staff:
            operator = staff.rig.gateway.operator
            await staff.limit(1.0, priority=5)
            await until(lambda: operator.status()["target_watts"] == 1000, 2)
            await staff.limit(2.0, priority=1)
            await until(lambda: operator.status()["target_watts"] == 2000, 2)
            await staff.limit(1.5, priority=1)
            await until(lambda: operator.status()["target_watts"] == 1500, 2)

    asyncio.run(main())


def test_an_event_that_makes_no_sense_does_not_stop_the_others() -> None:
    async def main() -> None:
        async with linked() as staff:
            await staff.limit(-3.0)
            await staff.limit(2.0)
            operator = staff.rig.gateway.operator
            await until(lambda: operator.status()["target_watts"] == 2000, 2)

    asyncio.run(main())


def test_the_commands_of_the_grid_operator(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def main() -> None:
        async with linked() as staff:

            async def ebb(*arguments: str) -> tuple[int, str]:
                line = ["grid", *arguments, "--url", staff.url]
                return await asyncio.to_thread(cli.main, line), capsys.readouterr().out

            operator = staff.rig.gateway.operator
            monkeypatch.setenv("EBB_GRID_STAFF_SECRET", "wrong")
            assert (await ebb("call", "2"))[0] == 1
            monkeypatch.setenv("EBB_GRID_STAFF_SECRET", "staff")
            code, name = await ebb("call", "2", "1.9", "--minutes", "0.02")
            assert code == 0
            assert name.strip() in staff.store["events"]
            await until(lambda: operator.phase is Phase.EVENT, 2)
            await until(lambda: bool(staff.store["reports"]), 6)
            _, shown = await ebb("reports")
            assert shown.count("from ") == 2
            assert re.search(r"demand   PEAK +\d\.\d+ KW", shown)
            _, name = await ebb("call", "1.8")
            await until(lambda: operator.phase is Phase.EVENT, 2)
            assert await ebb("cancel", name.strip()) == (0, "")
            await until(lambda: operator.phase is not Phase.EVENT, 2)

    asyncio.run(main())


def test_a_grid_operator_with_its_own_certificate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    certificate, key = tmp_path / "tls.crt", tmp_path / "tls.key"
    make = "openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=grid"
    names = [
        "-addext",
        "subjectAltName=IP:127.0.0.1",
        "-keyout",
        str(key),
        "-out",
        str(certificate),
    ]
    subprocess.run([*make.split(), *names], check=True, capture_output=True)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    url = f"https://127.0.0.1:{port}"
    monkeypatch.setenv("EBB_GRID_STAFF_SECRET", "staff")
    monkeypatch.setenv("EBB_GRID_SITE_SECRET", "site-secret")
    serve = ["grid", "serve", "--port", str(port), "--certificate", str(certificate)]
    command = "import sys; from ebb.cli import main; sys.exit(main())"
    server = subprocess.Popen(
        [sys.executable, "-c", command, *serve, "--certificate-key", str(key)]
    )

    def reached() -> bool:
        with socket.socket() as probe:
            return probe.connect_ex(("127.0.0.1", port)) == 0

    async def main() -> None:
        await until(reached, 20)
        call = ["grid", "call", "1", "--url", url]  # Two idle servers draw 1.28 kW.
        assert await asyncio.to_thread(cli.main, call) == 1  # Nobody vouches for this server.
        monkeypatch.setenv("EBB_GRID_CA", str(certificate))
        assert await asyncio.to_thread(cli.main, call) == 0
        for trusted in (None, certificate):
            grid = GridConfig(url, grid_operator.SITE, "site-secret", "hall", ca_file=trusted)
            async with rig(2, grid=replace(grid, poll_seconds=0.1)) as r:
                link = r.gateway.grid
                assert link is not None
                if trusted:
                    await until(lambda: r.gateway.operator.phase is Phase.EVENT, 5)
                else:
                    await asyncio.sleep(1)
                assert link.status()["enrolled"] is bool(trusted)

    try:
        asyncio.run(main())
    finally:
        server.terminate()
        server.wait()


def test_a_push_message_is_faster_than_asking() -> None:
    async def main() -> None:
        async with linked(poll=600, push=True) as staff:
            operator = staff.rig.gateway.operator
            await staff.limit(2.0)
            await until(lambda: operator.phase is Phase.EVENT, 2)
            address = f"{staff.rig.url}/openadr/notify"
            async with staff.rig.http.post(address, json={}) as reply:
                assert reply.status == 401

    asyncio.run(main())


def test_the_power_log_averages_over_any_time() -> None:
    log = PowerLog(seconds=100)
    for second in range(1, 11):
        log.add(second, 1, 100 * second)
    found = log.between(2.5, 5)
    assert found is not None
    assert found.mean == pytest.approx((0.5 * 300 + 400 + 500) / 2.5)
    assert found.peak == 500
    assert found.covered == 1
    half = log.between(5, 15)
    assert half is not None
    assert half.covered == 0.5
    assert log.between(20, 30) is None
    log.add(200, 1, 1)
    assert log.between(0, 100) is None


def test_the_link_is_configured_without_secrets_and_with_encryption() -> None:
    servers = '[[servers]]\nurl = "http://a"\n[[servers]]\nurl = "http://b"\n'
    text = servers + (
        '[openadr]\nurl = "https://vtn.example/3.1.0/"\nclient_id = "me"\n'
        'client_secret_env = "SECRET"\nsite = "north-hall"\n'
    )
    config = parse(text, {"SECRET": "s"})
    assert config.grid == GridConfig("https://vtn.example/3.1.0", "me", "s", "north-hall")
    with pytest.raises(ValueError, match="https"):
        parse(text.replace("https", "http"), {"SECRET": "s"})
    private = parse(text + 'ca_file = "/etc/ca.crt"\n', {"SECRET": "s"}).grid
    assert private is not None
    assert private.ca_file == Path("/etc/ca.crt")
