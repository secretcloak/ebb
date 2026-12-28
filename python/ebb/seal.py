"""Receipts that show that a promise was kept, but not how much power was used.

Readings every ten seconds say a lot about a data center: how busy it is, when a new model is
trained, what a customer does. So a meter can sign a seal instead of each reading. The site gets the
openings, and can prove that every five minutes stayed below the promised level.

The arithmetic is in ``seal``, a small library in Rust. ``seal/build.sh`` builds it.
"""

from __future__ import annotations

import ctypes
import os
import secrets
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from ebb.ledger import READING_SECONDS, Ledger, Signer, Statement

RESPONSE_SECONDS = 60
INTERVAL_SECONDS = 300
_MOST_BYTES = 4096  # Of a proof.


@dataclass(frozen=True)
class Opening:
    """What a seal hides. Only the site knows it."""

    joules: int
    secret: bytes

    def packed(self) -> bytes:
        return self.joules.to_bytes(8, "little") + self.secret


@cache
def _library() -> ctypes.CDLL:
    name = "libebb_seal.dylib" if sys.platform == "darwin" else "libebb_seal.so"
    built = Path(__file__).parents[2] / "seal/target/release" / name
    path = Path(os.environ.get("EBB_SEAL_LIBRARY", built))
    if not path.exists():
        raise RuntimeError(f"private receipts need {path}, which seal/build.sh makes")
    library = ctypes.CDLL(str(path))
    size, data = ctypes.c_size_t, ctypes.c_char_p
    library.ebb_seal.argtypes = [data, data]
    library.ebb_seal.restype = None
    library.ebb_seal_prove.argtypes = [data, size, data, size, data, size, data, data, size]
    library.ebb_seal_prove.restype = size
    library.ebb_seal_open_sum.argtypes = [data, size, data]
    library.ebb_seal_open_sum.restype = None
    return library


def available() -> bool:
    try:
        _library()
    except RuntimeError:
        return False
    return True


def seal(opening: Opening) -> bytes:
    out = ctypes.create_string_buffer(32)
    _library().ebb_seal(opening.packed(), out)
    return out.raw


class SealingMeter:
    """Signs a seal of the energy of each ten seconds, and hands the opening to the site.

    ``secret`` makes the number that hides a reading, given the number of the reading. A real meter
    never uses the same one twice, and only a simulation should pass one.
    """

    def __init__(
        self, signer: Signer, start: int, secret: Callable[[int], bytes] | None = None
    ) -> None:
        self._signer = signer
        self._start = start
        self._number = 0
        self._secret = secret or (lambda _: secrets.token_bytes(32))

    def read(self, joules: float) -> tuple[Statement, Opening]:
        opening = Opening(round(joules), self._secret(self._number))
        sealed = self._signer.sign(
            "sealed",
            number=self._number,
            start=self._start,
            seconds=READING_SECONDS,
            seal=seal(opening).hex(),
        )
        self._number += 1
        self._start += READING_SECONDS
        return sealed, opening


def private_receipt(
    ledger: Ledger,
    promise: int,
    call: int,
    site: Signer,
    openings: Sequence[Opening],
    show_energy: bool = False,
) -> dict[str, object]:
    """Everything from the promise until now, with a proof that the promise was kept.

    ``openings`` belong to the readings of the event. If the promise was broken there is no proof,
    and the receipt has none. With ``show_energy`` it shows the energy of the whole event, which a
    grid operator may need to pay for the cut, and still no single reading.
    """
    fields = ledger[promise].fields
    watts, seconds = int(fields["watts"]), int(fields["seconds"])
    if len(openings) * READING_SECONDS != seconds:
        raise ValueError("there must be one opening for each reading of the event")
    receipt = ledger.receipt(promise, call, site) | {"format": "ebb private receipt 1"}
    packed = b"".join(opening.packed() for opening in openings)
    low = [i for i, o in enumerate(openings) if o.joules <= watts * READING_SECONDS]
    if low and (low[0] + 1) * READING_SECONDS <= RESPONSE_SECONDS:
        each = INTERVAL_SECONDS // READING_SECONDS
        first = RESPONSE_SECONDS // READING_SECONDS + each
        limits = [(low[0], low[0] + 1, watts * READING_SECONDS)]
        limits += [
            (end - each, end, watts * INTERVAL_SECONDS) for end in range(first, len(openings) + 1)
        ]
        proof = _prove(ledger[call].text.encode(), packed, limits)
        if proof:
            receipt["proof"] = {"reached": low[0], "bytes": proof.hex()}
    if show_energy:
        out = ctypes.create_string_buffer(40)
        _library().ebb_seal_open_sum(packed, len(openings), out)
        receipt["energy"] = {
            "joules": int.from_bytes(out.raw[:8], "little"),
            "secret": out.raw[8:].hex(),
        }
    return receipt


def _prove(context: bytes, packed: bytes, limits: Sequence[tuple[int, int, int]]) -> bytes:
    numbers = b"".join(value.to_bytes(8, "little") for limit in limits for value in limit)
    out = ctypes.create_string_buffer(_MOST_BYTES)
    length = _library().ebb_seal_prove(
        context,
        len(context),
        packed,
        len(packed) // 40,
        numbers,
        len(limits),
        secrets.token_bytes(32),
        out,
        _MOST_BYTES,
    )
    return out.raw[:length]
