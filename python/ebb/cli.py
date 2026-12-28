"""The ``ebb`` command."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import ssl
import sys
import time
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ebb import __version__
from ebb._engine import BatteryConfig, BuildingConfig, Priority, Replay, TrainingJobConfig
from ebb.events import run_event
from ebb.replay import PriorityMix, encode, load_azure, with_mix
from ebb.sources import SOURCES, ChecksumError, data_dir, fetch

if TYPE_CHECKING:
    from ebb.gateway.config import Config
    from ebb.gateway.grid_desk import Desk


def _show_progress(done: int, total: int) -> None:
    if sys.stderr.isatty():
        print(f"\r  {done / total:6.1%} of {total / 1e6:,.0f} MB", end="", file=sys.stderr)


def _source_name(value: str) -> str:
    if value not in SOURCES:
        raise argparse.ArgumentTypeError(f"no source named {value!r}; try: {', '.join(SOURCES)}")
    return value


def _data_list(_: argparse.Namespace) -> int:
    for source in SOURCES.values():
        print(f"{source.name:20} {source.bytes / 1e6:7,.0f} MB  {source.license}  {source.about}")
    return 0


def _data_fetch(args: argparse.Namespace) -> int:
    folder: Path = args.folder or data_dir()
    for name in args.names or SOURCES:
        print(f"{name}: downloading to {folder}", file=sys.stderr)
        path = fetch(SOURCES[name], folder, _show_progress)
        print(f"\r{name}: checksum matches", file=sys.stderr)
        print(path)
    return 0


def _replay_build(args: argparse.Namespace) -> int:
    folder: Path = args.folder or data_dir()
    services = []
    for name in ("code", "conversation"):
        path = fetch(SOURCES[f"azure-{name}"], folder, _show_progress)
        print(f"reading {path}", file=sys.stderr)
        services.append(load_azure(path, name))
    content = encode(services)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(content)
    print(f"{args.output}: {len(content) / 1e3:,.0f} kB")
    return 0


def _mix(value: str) -> tuple[str, PriorityMix]:
    match = re.fullmatch(r"(\w+)=(\d+)/(\d+)/(\d+)", value)
    if match is None or sum(shares := [int(part) for part in match.groups()[1:]]) != 100:
        raise argparse.ArgumentTypeError(f"{value!r} is not like code=60/25/15, adding up to 100")
    return match[1], PriorityMix(*(share / 100 for share in shares))


def _replay_mix(args: argparse.Namespace) -> int:
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(with_mix(args.input.read_bytes(), dict(args.mixes)))
    return 0


_BATTERY_SECONDS = 15 * 60  # For which it can give all of its power.


def _percent(value: str) -> float:
    match = re.fullmatch(r"(\d+(?:\.\d+)?)%?", value)
    if match is None or not 0 < float(match[1]) < 100:
        raise argparse.ArgumentTypeError(f"{value!r} is not a percentage between 0 and 100")
    return float(match[1]) / 100


def _event(args: argparse.Namespace) -> int:
    replay = Replay.parse(args.replay.read_bytes())
    start = replay.common_start + round(args.hour * 3600)
    job = TrainingJobConfig()
    training = [job] * args.training
    building = BuildingConfig() if args.building else None
    battery = None
    if args.battery is not None:
        battery = BatteryConfig(args.battery * 1e3, args.battery * 1e3 * _BATTERY_SECONDS)
    result = run_event(
        replay,
        start,
        args.cut,
        args.minutes,
        recovery_minutes=0,
        training=training,
        building=building,
        battery=battery,
        plan_ahead=args.plan,
    )
    reached = "never" if result.reached_after is None else f"after {result.reached_after} s"
    gpus = "1,000 GPUs"
    if training:
        gpus += f" that answer and {job.servers * job.hardware.gpus * len(training):,} that train"
    if building is not None:
        gpus += ", with cooling"
    if battery is not None:
        gpus += f" and a battery of {args.battery:g} kW"
    print(f"Simulated: {gpus}, a {args.cut:.0%} cut for {args.minutes} minutes")
    print(f"  power before               {result.baseline / 1e3:7.0f} kW")
    print(f"  target                     {result.target / 1e3:7.0f} kW, reached {reached}")
    print(f"  average during the event   {result.average / 1e3:7.0f} kW")
    print(f"  highest five minutes       {result.highest_interval / 1e3:7.0f} kW")
    if result.shortfall >= 500:
        print(f"  reported as out of reach   {result.shortfall / 1e3:7.0f} kW")
    print(f"  slowest 1% of urgent       {result.urgent_total:7.2f} x a normal day")
    print(f"  slowest 1% of standard     {result.standard_total:7.2f} x a normal day")
    print(f"  most flexible work waiting {result.held:7,} requests")
    postponed = result.waiting_gpu_seconds / 3600
    print(f"  waiting work would take    {postponed:7.0f} GPU-hours")
    if training:
        delay = sum(result.training_delay) / len(training) / 60
        print(f"  training is behind by      {delay:7.1f} minutes")
        print(f"  training steps done twice  {sum(result.repeated_steps):7,}")
    if battery is not None:
        given = -float(result.battery[result.battery < 0].sum()) / 3.6e6
        print(f"  given by the battery       {given:7.1f} kWh")
    print("  kept" if result.kept else "  not kept")
    return 0 if result.kept else 3


def _bench_entry(args: argparse.Namespace) -> Callable[[dict[str, Any]], Any]:
    from ebb.bench.entries import ENTRIES, PROMISES
    from ebb.bench.protocol import Function, Program

    own = PROMISES if args.contest == "promises" else ENTRIES
    if args.command[0].startswith("ebb:"):
        name = args.command[0].removeprefix("ebb:")
        if name not in own:
            raise ValueError(f"no entry {name!r}; try: {', '.join(own)}")
        return lambda first: Function(own[name], first)
    return lambda first: Program(args.command, first)


def _bench(args: argparse.Namespace) -> int:
    from ebb.bench import promises, run
    from ebb.bench.scenarios import scenarios

    if not args.command:
        raise ValueError("say how to start the controller, such as: -- python my_controller.py")
    entry = _bench_entry(args)
    replay = Replay.parse(args.replay.read_bytes())
    name = args.name or " ".join(args.command)
    if args.contest == "promises":
        records = promises.Records.read(replay, args.usual, args.lowest)
        result = promises.summary(name, promises.ask_all(records, entry))
        print(f"kept      {result['kept_share']:.1%} of {result['promises']} promises")
        print(f"promised  {result['promised_share']:.1%} of what was possible")
    else:
        events = [s for s in scenarios(args.quick) if args.only in s.name]
        if not events:
            raise ValueError(f"no event has {args.only!r} in its name")

        def show(outcome: run.Outcome) -> None:
            problem = f"  {outcome.problem}" if outcome.problem else ""
            kept = "kept" if outcome.kept else "BROKEN"
            print(f"{outcome.scenario.name:34} {kept:6} {outcome.score:5.1f}{problem}", flush=True)

        outcomes = run.play_all(replay, events, entry, args.threads, show)
        result = run.summary(name, outcomes)
        print(f"kept      {result['kept']} of {result['events']} limits")
        print(f"urgent    {result['worst_urgent_slowdown']:.2f} x a normal day at worst")
        print(f"postponed {result['postponed_gpu_hours']:,.0f} GPU-hours")
    print(f"score     {result['score']:.1f} of 100")
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=1) + "\n")
    return 0


def _serve(app: Any, host: str, port: int, **options: Any) -> int:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    uvicorn.run(app, host=host, port=port, access_log=False, log_level="warning", **options)
    return 0


def serve_gateway(config: Config, host: str, port: int) -> int:
    """Run the gateway until it is told to stop."""
    import uvicorn

    from ebb.gateway.app import create_app

    app = create_app(config)

    class Server(uvicorn.Server):
        def handle_exit(self, *signal: Any) -> None:
            # Answers that have begun may take a while. Another copy need not wait for that.
            app.state.gateway.retire()
            super().handle_exit(*signal)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    # A client loses the request that it sends just when an idle connection is closed. Clients and
    # load balancers usually close theirs after a minute, so the gateway waits longer than that.
    Server(
        uvicorn.Config(
            app,
            host=host,
            port=port,
            access_log=False,
            log_level="warning",
            timeout_keep_alive=75,
        )
    ).run()
    return 0


def _gateway(args: argparse.Namespace) -> int:
    from ebb.gateway.config import Config, GridConfig, ServerConfig, load
    from ebb.gateway.grid_operator import SITE

    if args.config is not None:
        config = load(args.config)
    else:
        urls = [f"{args.stand_ins}/{number}" for number in range(args.servers)]
        config = Config(
            servers=tuple(ServerConfig(url, f"{url}/agent") for url in urls),
            operator_key=os.environ.get("EBB_OPERATOR_KEY"),
            grid=args.grid and GridConfig(args.grid, SITE, _secret("SITE"), "practice-site"),
        )
    print(f"gateway: http://{args.host}:{args.port}/v1", file=sys.stderr)
    return serve_gateway(config, args.host, args.port)


def _stand_ins(args: argparse.Namespace) -> int:
    from ebb.gateway.stand_in import create_app

    address = f"http://{args.host}:{args.port}"
    if args.gpus is not None:
        print(f"a simulated server: {address}", file=sys.stderr)
        return _serve(create_app(1, prefix="", gpus=args.gpus), args.host, args.port)
    print(f"{args.servers} simulated servers: {address}/0 to /{args.servers - 1}", file=sys.stderr)
    return _serve(create_app(args.servers), args.host, args.port)


def _traffic(args: argparse.Namespace) -> int:
    from ebb.gateway.traffic import play

    replay = Replay.parse(args.replay.read_bytes())
    start = replay.common_start + round(args.hour * 3600)
    answers = asyncio.run(play(args.url, replay, start, args.scale, args.minutes * 60))
    print(f"{len(answers):,} requests, {sum(a.status != 200 for a in answers):,} failed")
    for priority in Priority:
        times = sorted(a.total for a in answers if a.priority is priority and a.status == 200)
        if times:
            print(
                f"  {priority.name.lower():9} half within {times[len(times) // 2]:6.2f} s, "
                f"99% within {times[len(times) * 99 // 100]:6.2f} s"
            )
    return 0


def _secret(who: str) -> str:
    name = f"EBB_GRID_{who}_SECRET"
    if not (value := os.environ.get(name)):
        raise ValueError(f"set {name} first, see docs/openadr.md")
    return value


def _grid_serve(args: argparse.Namespace) -> int:
    from ebb.gateway.grid_operator import create_app

    app = create_app(_secret("STAFF"), _secret("SITE"))
    options = {}
    if args.certificate is not None:
        options = {"ssl_certfile": args.certificate, "ssl_keyfile": args.certificate_key}
    print(
        f"practice grid operator: http{'s' if options else ''}://{args.host}:{args.port}",
        file=sys.stderr,
    )
    return _serve(app, args.host, args.port, **options)


def _at_the_desk(url: str, work: Callable[[Desk], Awaitable[None]]) -> int:
    import aiohttp

    from ebb.gateway.grid_desk import Desk
    from ebb.gateway.grid_operator import STAFF

    async def main() -> None:
        trusted = os.environ.get("EBB_GRID_CA")  # If the server made its own certificate.
        context = ssl.create_default_context(cafile=trusted)
        connector = aiohttp.TCPConnector(ssl=context)
        async with aiohttp.ClientSession(connector=connector) as session:
            desk = Desk(session, url)
            await desk.sign_in(STAFF, _secret("STAFF"))
            await work(desk)

    try:
        asyncio.run(main())
    except aiohttp.ClientError as error:
        raise ValueError(f"the grid operator at {url} did not help: {error}") from error
    return 0


def _grid_call(args: argparse.Namespace) -> int:
    async def work(desk: Desk) -> None:
        start = time.time() + args.notice * 60
        print(await desk.ask(args.kilowatts, args.minutes * 60, start))

    return _at_the_desk(args.url, work)


def _grid_cancel(args: argparse.Namespace) -> int:
    async def work(desk: Desk) -> None:
        await desk.call("DELETE", f"/events/{args.event}")

    return _at_the_desk(args.url, work)


def _grid_reports(args: argparse.Namespace) -> int:
    async def work(desk: Desk) -> None:
        for report in await desk.call("GET", "/reports"):
            print(report["reportName"])
            described = report["payloadDescriptors"]
            for interval in report["resources"][0]["intervals"]:
                print(f"  from {interval['intervalPeriod']['start']}")
                quality = interval["payloads"][-1]["values"][0]
                if quality != "OK":
                    print(f"    the readings are {quality.lower()}")
                for payload, about in zip(interval["payloads"][:-1], described, strict=False):
                    print(
                        f"    {about['payloadType'].lower():8} {about.get('readingType', ''):7}"
                        f"{payload['values'][0]:>9} {about.get('units', '')}"
                    )

    return _at_the_desk(args.url, work)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ebb", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(required=True, metavar="command")

    data = commands.add_parser("data", help="list and download the public data")
    actions = data.add_subparsers(required=True, metavar="action")
    actions.add_parser("list", help="show each source and its licence").set_defaults(run=_data_list)
    get = actions.add_parser("fetch", help="download sources and check them")
    get.add_argument("names", nargs="*", type=_source_name, metavar="name")
    get.add_argument("--folder", type=Path, help="where to put the files (default: data/raw)")
    get.set_defaults(run=_data_fetch)

    replay = commands.add_parser("replay", help="work with replay files")
    actions = replay.add_subparsers(required=True, metavar="action")
    build = actions.add_parser("build", help="make the Azure replay file from the raw traces")
    build.add_argument("output", type=Path, help="the .ebbr file to write")
    build.add_argument("--folder", type=Path, help="where the raw files are (default: data/raw)")
    build.set_defaults(run=_replay_build)

    mix = actions.add_parser("mix", help="copy a replay file with other request priorities")
    mix.add_argument("input", type=Path)
    mix.add_argument("output", type=Path)
    mix.add_argument(
        "mixes",
        nargs="+",
        type=_mix,
        metavar="service=urgent/standard/flexible",
        help="shares in percent, such as code=60/25/15",
    )
    mix.set_defaults(run=_replay_mix)

    event = commands.add_parser("event", help="simulate a grid event (exit code 3: not kept)")
    event.add_argument("--cut", type=_percent, default=0.25, help="how much power (default: 25%%)")
    event.add_argument("--hour", type=float, default=14.5, help="hours into the recording")
    event.add_argument("--minutes", type=int, default=30, help="how long it lasts")
    event.add_argument(
        "--training", type=int, default=0, help="training jobs with 512 GPUs each (default: none)"
    )
    event.add_argument(
        "--building", action="store_true", help="count power losses and cooling as well"
    )
    event.add_argument(
        "--battery", type=float, metavar="KW", help="a battery that gives this for 15 minutes"
    )
    event.add_argument("--plan", action="store_true", help="plan the whole event ahead")
    event.add_argument("--replay", type=Path, default=Path("data/replays/azure-2024.ebbr"))
    event.set_defaults(run=_event)

    bench = commands.add_parser("bench", help="score a controller, see docs/benchmark.md")
    bench.add_argument("contest", choices=("cuts", "promises"))
    bench.add_argument(
        "command", nargs="*", help="starts the controller, or ebb:planner for one that comes along"
    )
    bench.add_argument("--quick", action="store_true", help="six events instead of all 54")
    bench.add_argument("--only", default="", metavar="TEXT", help="events with this in their name")
    bench.add_argument("--threads", type=int, default=4)
    bench.add_argument("--name", help="for the table of results")
    bench.add_argument("--output", type=Path, help="a JSON file for the results")
    bench.add_argument("--replay", type=Path, default=Path("data/replays/azure-2024.ebbr"))
    bench.add_argument("--usual", type=Path, default=Path("data/twin/usual-power.csv"))
    bench.add_argument("--lowest", type=Path, default=Path("data/twin/deepest-cut.csv"))
    bench.set_defaults(run=_bench)

    def address(command: argparse.ArgumentParser, port: int) -> None:
        command.add_argument("--host", default="127.0.0.1")
        command.add_argument("--port", type=int, default=port)

    gateway = commands.add_parser("gateway", help="put live AI servers behind Ebb")
    behind = gateway.add_mutually_exclusive_group(required=True)
    behind.add_argument("--config", type=Path, help="a TOML file, see docs/gateway.md")
    behind.add_argument("--stand-ins", metavar="URL", help="address of `ebb stand-ins`")
    gateway.add_argument("--servers", type=int, default=8, help="how many stand-ins (default: 8)")
    gateway.add_argument("--grid", metavar="URL", help="address of `ebb grid serve`")
    address(gateway, 8080)
    gateway.set_defaults(run=_gateway)

    stand_ins = commands.add_parser("stand-ins", help="play AI servers with simulated GPUs")
    stand_ins.add_argument("--servers", type=int, default=8)
    stand_ins.add_argument(
        "--gpus",
        type=Path,
        metavar="FOLDER",
        help="play one server, and show its GPUs to agent/fake-nvml through this folder",
    )
    address(stand_ins, 9000)
    stand_ins.set_defaults(run=_stand_ins)

    traffic = commands.add_parser("traffic", help="send recorded traffic to a live server")
    traffic.add_argument("url", help="such as http://127.0.0.1:8080")
    traffic.add_argument("--minutes", type=float, default=10)
    traffic.add_argument("--hour", type=float, default=14.5, help="hours into the recording")
    traffic.add_argument(
        "--scale", type=float, default=0.32, help="0.04 for each server (default: for 8)"
    )
    traffic.add_argument("--replay", type=Path, default=Path("data/replays/azure-2024.ebbr"))
    traffic.set_defaults(run=_traffic)

    grid = commands.add_parser("grid", help="play the grid operator, over OpenADR 3")
    actions = grid.add_subparsers(required=True, metavar="action")
    serve = actions.add_parser("serve", help="run a practice server")
    address(serve, 8090)
    serve.add_argument("--certificate", type=Path, help="a PEM file, for https")
    serve.add_argument("--certificate-key", type=Path)
    serve.set_defaults(run=_grid_serve)
    call = actions.add_parser("call", help="ask the sites to stay below a limit")
    call.add_argument(
        "kilowatts", type=float, nargs="+", help="the limit, or one for each interval"
    )
    call.add_argument("--minutes", type=float, default=30, help="length of each interval")
    call.add_argument("--notice", type=float, default=0, help="minutes until it starts")
    call.set_defaults(run=_grid_call)
    cancel = actions.add_parser("cancel", help="end or withdraw an event")
    cancel.add_argument("event", help="its id, as printed by `ebb grid call`")
    cancel.set_defaults(run=_grid_cancel)
    reports = actions.add_parser("reports", help="show what the sites reported")
    reports.set_defaults(run=_grid_reports)
    for command in (call, cancel, reports):
        command.add_argument(
            "--url", default=os.environ.get("EBB_GRID_URL", "http://127.0.0.1:8090")
        )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return int(args.run(args))
    except (ChecksumError, OSError, ValueError) as error:
        print(f"ebb: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
