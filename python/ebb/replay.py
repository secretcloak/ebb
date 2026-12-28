"""Turn raw traffic records into the small replay files that the engine plays back.

A replay file (``.ebbr``) keeps, for each service, the number of requests in every ten-second bin
and a sample of real request sizes for every hour. All numbers are little-endian::

    "EBBR", u16 version, u16 seconds per bin, u8 number of services
    for each service:
        u8 name length, name
        i64 Unix time of the first bin
        3 x u16 share of urgent, standard and flexible requests, in units of 0.01%
        u32 number of bins, then each count as a varint
        u32 number of hours, then for each hour:
            u16 number of sizes, then u16 context tokens and u16 generated tokens for each
"""

from __future__ import annotations

import struct
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

import numpy as np
import numpy.typing as npt

BIN_SECONDS = 10
SIZES_PER_HOUR = 512
_CONTEXT_GROUPS = 32
_DRAWS = 256
_HOUR = 3600

IntArray = npt.NDArray[np.int64]


@dataclass(frozen=True)
class PriorityMix:
    """The share of a service's requests that Ebb labels urgent, standard and flexible.

    This is an assumption. No public recording says which requests could have waited.
    See ``docs/assumptions.md``.
    """

    urgent: float
    standard: float
    flexible: float

    def __post_init__(self) -> None:
        parts = (self.urgent, self.standard, self.flexible)
        if min(parts) < 0 or abs(sum(parts) - 1) > 1e-9:
            raise ValueError(f"shares must be zero or more and add up to 1, got {parts}")


@dataclass(frozen=True)
class Traffic:
    """One service's requests: arrival times in Unix microseconds, and sizes in tokens."""

    name: str
    mix: PriorityMix
    arrival_us: IntArray
    context_tokens: IntArray
    generated_tokens: IntArray


DEFAULT_MIX = {
    "code": PriorityMix(urgent=0.60, standard=0.25, flexible=0.15),
    "conversation": PriorityMix(urgent=0.45, standard=0.25, flexible=0.30),
}


def load_azure(path: Path, name: str) -> Traffic:
    """Read one of the Azure 2024 traces."""
    try:
        import pyarrow as pa
        from pyarrow import csv
    except ImportError as error:
        raise RuntimeError(
            "building replays needs pyarrow: pip install 'ebb-grid[data]'"
        ) from error

    options = csv.ConvertOptions(column_types={"TIMESTAMP": pa.timestamp("us", tz="UTC")})
    table = csv.read_csv(path, convert_options=options)
    return Traffic(
        name=name,
        mix=DEFAULT_MIX[name],
        arrival_us=table["TIMESTAMP"].cast(pa.int64()).to_numpy(),
        context_tokens=table["ContextTokens"].to_numpy(),
        generated_tokens=table["GeneratedTokens"].to_numpy(),
    )


def _sample_sizes(context: IntArray, generated: IntArray, rng: np.random.Generator) -> IntArray:
    """Pick real requests so that the sample has nearly the same totals as the hour.

    A plain random sample would miss an hour's mean size by several percent, and power depends on
    it. So the hour is cut into equal groups by context size, each group is cut into equal parts by
    generated size, and one real request is drawn from each part. A few very long answers can still
    tip the balance, so this is done many times and the closest draw is kept.
    """
    n = len(context)
    if n <= SIZES_PER_HOUR:
        return np.column_stack([context, generated])
    per_group = SIZES_PER_HOUR // _CONTEXT_GROUPS
    order = np.lexsort((generated, context))
    ranked, lows, highs = [], [], []
    offset = 0
    for group in np.array_split(order, _CONTEXT_GROUPS):
        ranked.append(group[np.argsort(generated[group], kind="stable")])
        edges = offset + np.linspace(0, len(group), per_group + 1).astype(np.int64)
        lows.append(edges[:-1])
        highs.append(edges[1:])
        offset += len(group)
    draws = rng.integers(np.concatenate(lows), np.concatenate(highs), (_DRAWS, SIZES_PER_HOUR))
    picks = np.concatenate(ranked)[draws]
    error = np.maximum(
        np.abs(context[picks].mean(axis=1) / context.mean() - 1),
        np.abs(generated[picks].mean(axis=1) / generated.mean() - 1),
    )
    chosen = picks[error.argmin()]
    return np.column_stack([context[chosen], generated[chosen]])


def _varints(values: IntArray) -> bytes:
    out = bytearray()
    for value in values.tolist():
        while value > 0x7F:
            out.append(value & 0x7F | 0x80)
            value >>= 7
        out.append(value)
    return bytes(out)


def _shares(mix: PriorityMix) -> tuple[int, int, int]:
    urgent, standard = round(mix.urgent * 10_000), round(mix.standard * 10_000)
    return urgent, standard, 10_000 - urgent - standard


def _encode_service(traffic: Traffic, rng: np.random.Generator) -> bytes:
    if len(traffic.arrival_us) == 0:
        raise ValueError(f"{traffic.name}: no requests")
    largest = max(int(traffic.context_tokens.max()), int(traffic.generated_tokens.max()))
    if largest > 0xFFFF:
        raise ValueError(f"{traffic.name}: a request has {largest} tokens; the format allows 65535")

    order = np.argsort(traffic.arrival_us, kind="stable")
    seconds = traffic.arrival_us[order] // 1_000_000
    context = traffic.context_tokens[order]
    generated = traffic.generated_tokens[order]
    start = int(seconds[0]) // _HOUR * _HOUR
    counts = np.bincount((seconds - start) // BIN_SECONDS)
    hours = -(-len(counts) * BIN_SECONDS // _HOUR)
    edges = np.searchsorted(seconds, start + _HOUR * np.arange(hours + 1))

    name = traffic.name.encode()
    parts = [
        struct.pack("<B", len(name)),
        name,
        struct.pack("<q3H", start, *_shares(traffic.mix)),
        struct.pack("<I", len(counts)),
        _varints(counts),
        struct.pack("<I", hours),
    ]
    for first, last in pairwise(edges):
        sizes = _sample_sizes(context[first:last], generated[first:last], rng)
        parts += [struct.pack("<H", len(sizes)), sizes.astype("<u2").tobytes()]
    return b"".join(parts)


def encode(services: Sequence[Traffic], seed: int = 0) -> bytes:
    """Return the replay file for ``services``. The same input always gives the same bytes."""
    rng = np.random.default_rng(seed)
    header = struct.pack("<4sHHB", b"EBBR", 1, BIN_SECONDS, len(services))
    return header + b"".join(_encode_service(service, rng) for service in services)


def with_mix(data: bytes, mixes: Mapping[str, PriorityMix]) -> bytes:
    """Return a copy of a replay file in which the named services have other priorities."""
    out = bytearray(data)
    missing = set(mixes)
    count = data[8]
    at = 9
    for _ in range(count):
        name = data[at + 1 : at + 1 + data[at]].decode()
        at += 1 + data[at] + 8
        if name in mixes:
            struct.pack_into("<3H", out, at, *_shares(mixes[name]))
            missing.remove(name)
        (bins,) = struct.unpack_from("<I", data, at + 6)
        at += 10
        for _ in range(bins):
            while data[at] > 0x7F:
                at += 1
            at += 1
        (hours,) = struct.unpack_from("<I", data, at)
        at += 4
        for _ in range(hours):
            at += 2 + 4 * struct.unpack_from("<H", data, at)[0]
    if missing:
        raise ValueError(f"no service named {', '.join(sorted(missing))}")
    return bytes(out)
