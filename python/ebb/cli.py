"""The ``ebb`` command."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from ebb import __version__
from ebb.replay import encode, load_azure
from ebb.sources import SOURCES, ChecksumError, data_dir, fetch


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
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return int(args.run(args))
    except (ChecksumError, OSError) as error:
        print(f"ebb: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
